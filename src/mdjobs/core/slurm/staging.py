"""Running through $SCRATCH (port of run_opes_gmx.slurm, for every method; CLAUDE.md §7).

On a machine with paths.scratch, a SLURM job: tests that the results folder takes need_mb; copies the job directory's inputs
to scratch; restores earlier results; runs there; copies the whitelisted results back every sync_every_s, on SIGUSR1 and at
the end; and writes a full copy to <results>/<jobid>/. Which files are results comes from the method's outputs().

Safety:
- A results folder other than the job directory carries a record of the job that writes it (.mdjobs-owner.json); results of
  another job directory or identity, or result files without a record, are never continued without --allow-config-change.
- Nothing in the results folder is deleted: a file the run removed or renamed (so that a later job must not restore it) is
  moved to <results>/.replaced/staging-<jobid>/.
- Done markers are copied after the data they stand for, and only if that data was copied.
- If the final copy fails the job exits 1, is not resubmitted, and later jobs refuse to run until the files are rescued."""

from __future__ import annotations

import contextlib
import fnmatch
import json
import os
import shutil
import signal
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .. import identity as ident
from .. import log
from ..errors import ConfigError, ExitCode, MdjobsError
from ..jobdir import JOB_FILE, RESOLVED_FILE, ResolvedJob, load_resolved
from ..machines import expand
from ..runner import Hooks, Runner
from ..state import IDS_KEY, RUN_LOCK, RunLock, StateHandle, atomic_write_text
from .sbatch import SCRIPT_NAME
from .submit import queued_ids, sbatch

STATE_FILE = "state.json"
NEVER = (
    "inputs/",
    "staged_inputs/",
    "logs/",
    ".replaced/",
    "dryrun/",
    ".mdjobs",
    ".build-",
)  # not staged in either direction
OWNER_FILE = ".mdjobs-owner.json"  # in a results folder that is not the job directory
COPY_FAILED = ".mdjobs-copy-failed"  # in the job directory
INPUT_COPIES = "staged_inputs"  # in the run directory: the files of plugin.external_inputs()
DEFAULT_NEED_MB = 1000
DEFAULT_SYNC_S = 1800
SETTLE_S = 2.0  # before a missing file counts as removed (an engine may be renaming its checkpoint)


def _matches(rel: str, patterns: list[str]) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(rel, p) or fnmatch.fnmatchcase(name, p) for p in patterns)


def _is_marker(rel: str) -> bool:
    """Files whose presence lets a later job skip work: copied last."""
    name = rel.rsplit("/", 1)[-1]
    return name.endswith((".done", ".gro")) or name == ".prod_done"


def _walk_error(e: OSError) -> None:
    raise e


def _files(root: Path) -> Iterator[tuple[str, Path]]:
    """(relative path, path) of every file under root, leaving out <jobid>/ folders (full copies, never read back)."""
    for current, dirs, files in os.walk(root, onerror=_walk_error):
        if Path(current) == root:
            dirs[:] = [d for d in dirs if not d.isdigit()]
        for name in files:
            path = Path(current) / name
            yield path.relative_to(root).as_posix(), path


def _copy(source: Path, target: Path) -> None:
    """Atomic copy that keeps the modification time."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.stage.tmp")
    try:
        shutil.copy2(source, tmp)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _newer(source: Path, target: Path) -> bool:
    """rsync --update: copy unless the target is newer; the same time and size means the same file."""
    if not target.exists():
        return True
    a, b = source.stat(), target.stat()
    return a.st_mtime > b.st_mtime or (a.st_mtime == b.st_mtime and a.st_size != b.st_size)


@contextlib.contextmanager
def _handled(signum: int, message: str, install: bool):
    """Log instead of dying when `signum` arrives (the default action would cut a copy of the results short)."""
    if not install or threading.current_thread() is not threading.main_thread():
        yield
        return
    old = signal.signal(signum, lambda *_: log.warn(message))
    try:
        yield
    finally:
        signal.signal(signum, old)


def wanted(rj: ResolvedJob) -> bool:
    """Stage when the machine has a scratch area and this is a SLURM job."""
    return bool(rj.machine.paths.scratch and os.environ.get("SLURM_JOB_ID"))


class Staging:
    def __init__(self, rj: ResolvedJob):
        self.rj = rj
        self.job_id = os.environ["SLURM_JOB_ID"]
        job, machine = rj.job, rj.machine
        self.spec = rj.plugin.outputs(job)
        self.workdir = rj.workdir
        scratch = expand(machine.paths.scratch)
        if not scratch or "$" in scratch:
            raise ConfigError(
                f"paths.scratch of machine '{rj.machine_name}' ({machine.paths.scratch}) is not set in this job: "
                "check machines.yaml"
            )
        root = Path(scratch)
        self.run_dir = root if root.name == self.job_id else root / f"mdjobs-{job.name}-{self.job_id}"
        self.results = self._folder(machine.results_to(job.staging.results_to), "results_to")
        archive = job.staging.archive_to or "same"
        if archive == "none":
            self.archive = None
        elif archive == "same":
            self.archive = self.results / self.job_id
        else:
            self.archive = self._folder(archive, "archive_to") / self.job_id
        self.need_mb = job.staging.need_mb if job.staging.need_mb is not None else DEFAULT_NEED_MB
        self.every_s = job.staging.sync_every_s or DEFAULT_SYNC_S
        self.settle_s = SETTLE_S
        self.local_files: dict[Path, Path] = {}  # original input file -> its copy in the run directory
        self._known: set[str] = set()  # result files in the results folder, from this job or an earlier one
        self._lock = threading.RLock()  # SIGUSR1 may arrive while the main thread is copying

    def _folder(self, choice: str, key: str) -> Path:
        if choice == "home":
            return self.workdir
        if choice == "data":
            folder = self.rj.machine.data_folder(self.workdir)
            if folder is None:
                raise ConfigError(f"staging.{key}: data, but paths.data of this machine is not set in the job")
            return folder
        path = Path(expand(choice))
        if not path.is_absolute():
            raise ConfigError(f"staging.{key} must be home, data or an absolute path, not '{choice}'")
        return path

    # ------------------------------------------------------------------------------------------ start
    def space_test(self) -> None:
        """Quotas do not show in statvfs: really write need_mb MB where the results will go."""
        probe = self.results / f".space_test_{self.job_id}"
        try:
            self.results.mkdir(parents=True, exist_ok=True)
            block = b"\0" * (1 << 20)
            with open(probe, "wb") as fh:
                for _ in range(self.need_mb):
                    fh.write(block)
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as e:
            raise MdjobsError(
                f"cannot write {self.need_mb} MB to {self.results} (disk quota or permissions: {e}). Free space there and "
                "resubmit, or lower staging.need_mb if you are sure less is needed"
            ) from e
        finally:
            try:
                probe.unlink()
            except OSError:
                pass  # never written

    def selected(self, rel: str) -> bool:
        if rel == STATE_FILE or rel.startswith(NEVER) or rel.endswith(".tmp"):
            return False
        return _matches(rel, self.spec.whitelist()) and not _matches(rel, self.spec.exclude)

    def claim_results(self, allow_config_change: bool) -> None:
        """Make sure the files in a separate results folder are this job's before any of them is restored."""
        if self.results == self.workdir:
            return
        record = self.results / OWNER_FILE
        mine = {
            "workdir": str(self.workdir),
            "job": self.rj.job.name,
            "identity": ident.read_identity(self.workdir) or {},
        }
        problems: list[str] = []
        if record.is_file():
            try:
                old = json.loads(record.read_text())
            except ValueError:
                old = {}
            if old.get("workdir") != mine["workdir"]:
                problems.append(f"they belong to the job directory {old.get('workdir')}")
            problems += ident.diff_identity(old.get("identity", {}), mine["identity"])
        else:
            found = sorted(rel for rel, _ in _files(self.results) if self.selected(rel))
            if found:
                shown = ", ".join(found[:3]) + (" ..." if len(found) > 3 else "")
                problems.append(f"nothing records which job wrote them ({shown})")
        if problems:
            if not allow_config_change:
                raise ConfigError(
                    f"{self.results} holds results that this job must not continue:\n  - "
                    + "\n  - ".join(problems)
                    + "\nMove that folder aside or choose another staging.results_to; `mdjobs run --allow-config-change` "
                    "continues from those files."
                )
            log.warn(f"continuing from {self.results} although: " + "; ".join(problems))
        atomic_write_text(record, json.dumps(mine, indent=2, sort_keys=True) + "\n")

    def same_results_folder(self, allow_config_change: bool) -> None:
        """An earlier job of this directory copied its results somewhere: continuing elsewhere would start over."""
        previous = StateHandle(self.workdir / STATE_FILE).data.get("results_dir")
        if not previous or Path(previous) == self.results:
            return
        setting = "home" if Path(previous) == self.workdir else previous
        message = f"the earlier results of this job are in {previous}, but this job would use {self.results}"
        if not allow_config_change:
            raise ConfigError(
                f"{message} and start from the beginning. Set `staging.results_to: {setting}` and build again, or run "
                "with --allow-config-change if you mean to use the new folder (that also accepts a changed identity)."
            )
        log.warn(message)

    def prepare(self, allow_config_change: bool = False) -> None:
        marker = self.workdir / COPY_FAILED
        if marker.is_file():
            raise MdjobsError(
                f"an earlier job could not copy its results back: {marker.read_text().strip()}. Copy the files from that "
                f"scratch folder to the results folder, then delete {marker}."
            )
        log.info(f"staging: run in {self.run_dir}, results in {self.results}, full copy in {self.archive or 'none'}")
        self.same_results_folder(allow_config_change)
        self.space_test()
        self.claim_results(allow_config_change)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        for name in (JOB_FILE, RESOLVED_FILE, "identity.json", SCRIPT_NAME):  # all that the manifest check reads
            if (self.workdir / name).is_file():
                _copy(self.workdir / name, self.run_dir / name)
        shutil.copytree(self.workdir / "inputs", self.run_dir / "inputs", dirs_exist_ok=True)
        self._copy_external_inputs()
        restored = 0
        for rel, path in _files(self.results):
            if self.selected(rel):
                self._known.add(rel)
                if _newer(path, self.run_dir / rel):
                    _copy(path, self.run_dir / rel)
                    restored += 1
        if restored:
            log.info(f"staging: restored {restored} result file(s) from {self.results}")
        self._merge_state()

    def _copy_external_inputs(self) -> None:
        """Topologies and coordinates the job reads from outside its directory: the run reads copies in scratch."""
        for n, source in enumerate(self.rj.plugin.external_inputs(self.rj.job), 1):
            if not source.is_file():
                continue  # the identity check or the stage that needs it says what is missing
            target = self.run_dir / INPUT_COPIES / str(n) / source.name  # numbered: two files may share a name
            _copy(source, target)
            self.local_files[Path(source)] = target

    def _merge_state(self) -> None:
        """The history of earlier jobs (from the results folder) with the SLURM ids recorded at submission."""
        mine = StateHandle(self.workdir / STATE_FILE).data
        earlier = self.results / STATE_FILE
        data = StateHandle(earlier).data if earlier.is_file() else dict(mine)
        data[IDS_KEY] = list(dict.fromkeys([*data.get(IDS_KEY, []), *mine.get(IDS_KEY, [])]))
        atomic_write_text(self.run_dir / STATE_FILE, json.dumps(data, indent=2, sort_keys=True) + "\n")

    # ------------------------------------------------------------------------------------------ copy back
    def _copy_state(self) -> None:
        state = self.run_dir / STATE_FILE
        if not state.is_file():
            return
        data = StateHandle(state).data
        mine = StateHandle(self.workdir / STATE_FILE).data  # ids of jobs chained or submitted meanwhile
        data[IDS_KEY] = list(dict.fromkeys([*data.get(IDS_KEY, []), *mine.get(IDS_KEY, [])]))
        data["results_dir"] = str(self.results)
        try:  # for `status`, which cannot see the result files when they are not in the job directory
            progress = self.rj.plugin.progress(self.run_dir)
            data["staged_progress"] = {
                "stage": "finished"
                if progress.finished
                else f"{progress.stage} ({progress.index + 1}/{progress.n_stages})",
                "progress": f"{progress.done:g}/{progress.total:g} {progress.unit}".rstrip()
                if progress.done is not None and progress.total
                else "",
            }
        except Exception:  # a report only: never let it stop the copy
            pass
        text = json.dumps(data, indent=2, sort_keys=True) + "\n"
        for folder in dict.fromkeys((self.workdir, self.results)):
            atomic_write_text(folder / STATE_FILE, text)

    def _retire(self, rel: str) -> None:
        """The run no longer has this file: keep the copy in the results folder, out of the way of the next restore."""
        old = self.results / rel
        if old.is_file():
            base = self.results / ".replaced" / f"staging-{self.job_id}"
            target, n = base / rel, 1
            while target.exists():
                target, n = base / f"{rel}.{n}", n + 1
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(old, target)
        self._known.discard(rel)

    def sync(self) -> bool:
        """Copy the results back. False (and a loud message) when anything failed; those files exist only in scratch."""
        with self._lock:
            errors: list[str] = []
            try:
                if not (self.run_dir / "identity.json").is_file():
                    raise OSError(f"{self.run_dir} has lost its files; the results folder is left as it is")
                present = {rel: path for rel, path in _files(self.run_dir) if self.selected(rel)}
                missing = sorted(self._known - set(present))
                if missing:
                    time.sleep(self.settle_s)
                    for rel in [r for r in missing if not (self.run_dir / r).exists()]:
                        try:
                            self._retire(rel)
                        except OSError as e:
                            errors.append(f"{rel}: {e}")
                for rel in sorted(present, key=lambda r: (_is_marker(r), r)):
                    if errors and _is_marker(rel):
                        continue  # never mark as done what may not have arrived
                    try:
                        if _newer(present[rel], self.results / rel):
                            _copy(present[rel], self.results / rel)
                        self._known.add(rel)
                    except FileNotFoundError:
                        continue  # the engine renamed it while we were copying: the next copy takes it
                    except OSError as e:
                        errors.append(f"{rel}: {e}")
                self._copy_state()
            except OSError as e:
                errors.append(str(e))
            if errors:
                log.error(
                    f"################ RESULT COPY TO {self.results} FAILED (disk quota?) ################\n   "
                    + "\n   ".join(errors[:5])
                    + f"\n   the files stay in {self.run_dir}; copy them by hand before the scratch is cleaned"
                )
            return not errors

    def archive_all(self) -> None:
        """Every file of this job to <archive>/ (nothing is deleted anywhere)."""
        if self.archive is None:
            return
        with self._lock:
            errors: list[str] = []
            try:
                for rel, path in _files(self.run_dir):
                    if rel.startswith((".mdjobs", ".build-")) or rel.endswith(".stage.tmp"):
                        continue
                    try:
                        _copy(path, self.archive / rel)
                    except FileNotFoundError:
                        continue
                    except OSError as e:
                        errors.append(f"{rel}: {e}")
            except OSError as e:
                errors.append(str(e))
            if errors:
                log.error(
                    f"################ FULL COPY TO {self.archive} FAILED (disk quota?): {errors[0]} ################"
                )
            else:
                log.info(f"staging: full copy of the job in {self.archive}")

    # ------------------------------------------------------------------------------------------ run
    def run(
        self, *, allow_config_change: bool = False, hooks: Hooks | None = None, install_signals: bool = True
    ) -> int:
        lock = RunLock(self.workdir / RUN_LOCK)
        if not lock.acquire():
            raise MdjobsError(f"{self.workdir}: another job is working with this directory (it holds {RUN_LOCK})")
        try:
            with _handled(
                signal.SIGUSR1, "SIGUSR1 before or after the run: carrying on with the copy", install_signals
            ):
                return self._run_locked(allow_config_change, hooks, install_signals)
        finally:
            lock.release()

    def _run_locked(self, allow_config_change: bool, hooks: Hooks | None, install_signals: bool) -> int:
        # recorded first, so that build and submit on the login node see this job from its first second
        state = StateHandle(self.workdir / STATE_FILE)
        if self.job_id not in state.data.setdefault(IDS_KEY, []):
            state.data[IDS_KEY].append(self.job_id)
        state.mark_running(job_id=self.job_id)
        try:
            self.prepare(allow_config_change)
        except Exception as e:
            StateHandle(self.workdir / STATE_FILE).finish("failed", getattr(e, "exit_code", ExitCode.ERROR))
            raise
        stop = threading.Event()

        def periodic() -> None:
            while not stop.wait(self.every_s):
                self.sync()

        def on_usr1() -> None:
            log.info("SIGUSR1: the allocation ends soon, copying the results")
            self.sync()
            self.archive_all()

        hooks = hooks or Hooks()
        hooks.on_usr1 = on_usr1
        thread = threading.Thread(target=periodic, daemon=True)
        thread.start()
        code, copied = int(ExitCode.ERROR), False
        try:
            code = Runner(
                self.run_dir,
                allow_config_change=allow_config_change,
                hooks=hooks,
                install_signals=install_signals,
                local_files=self.local_files,
            ).run()
        finally:
            stop.set()
            thread.join(timeout=600)
            with _handled(signal.SIGTERM, "SIGTERM while copying the results: finishing the copy", install_signals):
                copied = self.sync()
                self.archive_all()
            if not copied:
                atomic_write_text(self.workdir / COPY_FAILED, f"job {self.job_id}, files in {self.run_dir}\n")
        if not copied and code in (ExitCode.OK, ExitCode.WALLTIME):
            return int(ExitCode.ERROR)
        return code


# --------------------------------------------------------------------------------------------- the job-side entry point
def resubmit(rj: ResolvedJob) -> None:
    """staging.auto_resubmit after a wall-time stop, unless chained jobs are already waiting."""
    me = os.environ.get("SLURM_JOB_ID")
    queued = queued_ids(rj.workdir)
    if queued is None:
        log.error(
            "auto_resubmit: squeue cannot be asked, so nothing was submitted; resubmit by hand if no job is waiting"
        )
        return
    waiting = [i for i in queued if i != me]
    if waiting:
        log.info(f"auto_resubmit: job(s) {', '.join(waiting)} are already queued; not submitting another")
        return
    try:
        log.info(f"auto_resubmit: submitted {sbatch(rj.workdir)}")
    except MdjobsError as e:
        log.error(f"auto_resubmit failed: {e}")


def results_are_here(rj: ResolvedJob, allow_config_change: bool) -> None:
    """A run in place after a staged one whose results are elsewhere would start from the beginning."""
    state_path = rj.workdir / STATE_FILE
    previous = StateHandle(state_path).data.get("results_dir")
    if not previous or Path(previous).resolve() == rj.workdir:
        return
    message = (
        f"the earlier results of this job are in {previous}, but this run is not staged (no SLURM job id or no "
        f"paths.scratch) and works in {rj.workdir}"
    )
    if not allow_config_change:
        raise ConfigError(
            f"{message}, where it would start from the beginning. Submit it as a staged job, or copy those results "
            "into the job directory and run with --allow-config-change (that also accepts a changed identity)."
        )
    lock = RunLock(rj.workdir / RUN_LOCK)
    if not lock.acquire():
        return  # another job works here: the runner says so and nothing is changed
    try:
        log.warn(f"{message}; carrying on in the job directory because of --allow-config-change")
        state = StateHandle(state_path)
        for key in ("results_dir", "staged_progress"):  # from now on the results are in the job directory
            state.data.pop(key, None)
        state.save()
    finally:
        lock.release()


def execute(
    workdir: str | Path,
    *,
    smoke: bool = False,
    allow_config_change: bool = False,
    hooks: Hooks | None = None,
    install_signals: bool = True,
) -> int:
    """`mdjobs run`: in place, or staged through scratch; then the resubmission the job asks for."""
    rj: Any = load_resolved(workdir)
    if wanted(rj) and not smoke:
        code = Staging(rj).run(allow_config_change=allow_config_change, hooks=hooks, install_signals=install_signals)
    else:
        if not smoke:
            results_are_here(rj, allow_config_change)
        code = Runner(
            rj.workdir,
            smoke=smoke,
            allow_config_change=allow_config_change,
            hooks=hooks,
            install_signals=install_signals,
        ).run()
    if code == ExitCode.WALLTIME and rj.job.staging.auto_resubmit and os.environ.get("SLURM_JOB_ID") and not smoke:
        resubmit(rj)
    return int(code)
