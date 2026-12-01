"""The job directory (CLAUDE.md §6): build, load, validate and the helpers that need to read it back.

M0 writes: job.yaml (verbatim), job.resolved.yaml, identity.json, inputs/ (+ MANIFEST.sha256) and whatever the plugin renders.
submit.sbatch comes with M4. Nothing here starts an engine.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from . import identity as ident
from . import log, registry
from .config import LoadedJob
from .errors import ConfigError
from .machines import REPO_ROOT, Machine
from .plugin import Issue, error, warn
from .slurm import sbatch
from .slurm.queue import squeue
from .state import IDS_KEY, RUN_LOCK, SMOKE_LOCK, StateHandle, atomic_write_text, is_job_active, lock_held

RESOLVED_FILE = "job.resolved.yaml"
JOB_FILE = "job.yaml"
REPLACED_DIR = ".replaced"


def recorded_ids(workdir: Path) -> list[str]:
    """Every SLURM job id submitted for this directory, and the one that last wrote state.json."""
    data = StateHandle(workdir / "state.json").data
    ids = [str(i) for i in data.get(IDS_KEY, [])]
    if data.get("job_id"):
        ids.append(str(data["job_id"]))
    return list(dict.fromkeys(ids))


def git_hash(repo: Path = REPO_ROOT) -> str:
    """Commit of the mdjobs checkout, read from .git without starting a process. 'unknown' when not available."""
    try:
        head = (repo / ".git" / "HEAD").read_text().strip()
        if head.startswith("ref:"):
            ref = head.split(None, 1)[1]
            p = repo / ".git" / ref
            if p.is_file():
                return p.read_text().strip()[:12]
            for line in (repo / ".git" / "packed-refs").read_text().splitlines():
                if line.endswith(" " + ref):
                    return line.split()[0][:12]
            return "unknown"
        return head[:12]
    except OSError:
        return "unknown"


# ------------------------------------------------------------------------------------------------ validate
def core_issues(loaded: LoadedJob) -> list[Issue]:
    job, plugin, machine, det = loaded.job, loaded.plugin, loaded.machine, loaded.detected
    issues: list[Issue] = []
    if job.machine and job.machine != det.name:
        issues.append(
            warn(
                "machine-mismatch",
                f"the job names machine '{job.machine}' but this host is '{det.name}' ({det.rule})",
                "machine",
                "jobs are submitted from the machine that runs them; submit will refuse",
            )
        )
    caps = machine.capabilities()
    for eng in sorted(plugin.engines):
        if eng not in caps:
            hint = "add it under `engines:` of this machine in machines.yaml"
            if eng == "gromacs_plumed" and "gromacs" in caps:
                hint = "set `engines.gromacs.plumed: true` if this GROMACS build has PLUMED"
            issues.append(
                error(
                    "engine-missing",
                    f"method '{plugin.name}' needs engine '{eng}', which machine '{det.name}' does not provide",
                    f"machines.yaml:{det.name}.engines",
                    hint,
                )
            )
    results_to = job.staging.results_to or machine.staging.results_to or "home"
    if results_to == "data" and not machine.paths.data:
        issues.append(
            error(
                "results-to-unavailable",
                f"staging.results_to is 'data' but machine '{det.name}' has no paths.data",
                "staging.results_to",
                "use results_to: home, an absolute path, or set paths.data in machines.yaml",
            )
        )
    elif results_to not in ("home", "data") and not results_to.startswith(("/", "$", "~")):
        issues.append(
            error(
                "results-to-invalid",
                f"staging.results_to '{results_to}' is not home, data or an absolute path",
                "staging.results_to",
            )
        )
    if job.staging.results_to is None and machine.staging.results_to is None and machine.paths.scratch:
        issues.append(
            warn(
                "staging-default",
                f"machine '{det.name}' has a scratch area; results_to defaults to 'home'",
                "staging.results_to",
                "set results_to explicitly (resubmissions must use the same one)",
            )
        )
    # adapters: static checks only
    from ..engines import get_adapter

    for eng in sorted(plugin.engines & caps):
        try:
            issues += get_adapter(eng, machine).available()
        except ConfigError as e:
            issues.append(error("engine-adapter", str(e)))
    # stage list
    try:
        stages = plugin.stages(job)
    except Exception as e:  # a plugin bug must be reported, not crash validate
        issues.append(error("stages-failed", f"{plugin.name}.stages() raised {type(e).__name__}: {e}"))
        stages = []
    seen: set[str] = set()
    for st in stages:
        if st.name in seen:
            issues.append(error("stage-duplicate", f"stage name '{st.name}' is used twice", "stages()"))
        seen.add(st.name)
        if st.reserved:
            issues.append(
                error(
                    "stage-reserved",
                    f"stage '{st.name}' is a {st.kind} stage; that type is reserved (interface only)",
                    "stages()",
                    "it needs a core implementation approved by the user first (CLAUDE.md §3.5)",
                )
            )
    issues += plugin.validate(job, machine)
    return issues


def has_errors(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)


# ------------------------------------------------------------------------------------------------ resolved job
def resolved_document(loaded: LoadedJob) -> dict[str, Any]:
    from .. import __version__

    return {
        "mdjobs": {"version": __version__, "git": git_hash()},
        "plugin": {"name": loaded.plugin.name, "version": loaded.plugin.version},
        "machine": {
            "name": loaded.detected.name,
            "rule": loaded.detected.rule,
            "entry": loaded.machine.model_dump(mode="json"),
        },
        "job": loaded.job.model_dump(mode="json", by_alias=True),
    }


@dataclass
class ResolvedJob:
    job: Any
    plugin: Any
    machine_name: str
    machine: Machine
    meta: dict[str, Any]
    workdir: Path


def load_resolved(workdir: str | Path) -> ResolvedJob:
    """Read job.resolved.yaml. The runner never re-detects the machine: it uses the one stored at build time."""
    workdir = Path(workdir).resolve()
    p = workdir / RESOLVED_FILE
    if not p.is_file():
        raise ConfigError(f"{p} not found: {workdir} is not a built job directory (run `mdjobs build JOB.yaml` first)")
    try:
        doc = yaml.safe_load(p.read_text())
        plugin = registry.get(doc["plugin"]["name"])
        machine = Machine.model_validate(doc["machine"]["entry"])
        job = registry.job_model(plugin.name).model_validate(doc["job"])
    except ConfigError:
        raise
    except Exception as e:
        raise ConfigError(
            f"{p} is not a valid resolved job ({type(e).__name__}: {e}); rebuild with `mdjobs build JOB.yaml --force`"
        ) from e
    return ResolvedJob(
        job=job, plugin=plugin, machine_name=doc["machine"]["name"], machine=machine, meta=doc, workdir=workdir
    )


def make_context(rj: ResolvedJob, *, smoke: bool = False, engines: dict | None = None):
    from .stages import StageContext

    rundir = rj.workdir / "dryrun" if smoke else rj.workdir
    rundir.mkdir(parents=True, exist_ok=True)
    return StageContext(
        job=rj.job,
        workdir=rundir,
        jobdir=rj.workdir,
        machine=rj.machine,
        engines=engines or {},
        state=StateHandle(rundir / "state.json"),
        smoke=smoke,
        budget_h=rj.machine.maxh,
    )


def stage_status(workdir: str | Path) -> list[tuple[str, bool]]:
    """[(stage name, done)] from the files on disk, with no engine involved."""
    rj = load_resolved(workdir)
    ctx = make_context(rj)
    return [(s.name, s.is_done(ctx)) for s in rj.plugin.stages(rj.job)]


# ------------------------------------------------------------------------------------------------ build
@dataclass
class BuildReport:
    workdir: Path
    written: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)  # hand-edited files that were not overwritten
    replaced: list[str] = field(default_factory=list)  # hand-edited files that --force replaced (copies in .replaced/)
    warnings: list[str] = field(default_factory=list)


def _rendered_files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def _backup(workdir: Path, rel: str) -> str:
    """Copy workdir/rel to .replaced/<rel>.<sha8> before it is overwritten. Returns that relative path."""
    src = workdir / rel
    back_rel = f"{REPLACED_DIR}/{rel}.{ident.sha256_file(src)[:8]}"
    back = workdir / back_rel
    back.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, back)
    return back_rel


def _install(src: Path, dst: Path) -> None:
    """Copy src to dst so that an interrupted build leaves the old or the new file, never a truncated one."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    try:
        shutil.copyfile(src, tmp)  # default permissions for a new file ...
        if dst.exists():
            shutil.copymode(dst, tmp)  # ... and those of the file it replaces
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _move_old_run(workdir: Path, keep: set[Path], identity_files: list[str]) -> str:
    """--force over another identity: move everything of the old run into .replaced/run-N/ so that none of its done markers or
    results can be taken for the new job's. Nothing is deleted. identity.json moves last, so an interrupted move is repeated."""
    root = workdir.resolve()
    inside = [f for f in identity_files if Path(f).resolve().is_relative_to(root)]
    if inside:
        raise ConfigError(
            f"{workdir}: --force would move the old run aside, but input file(s) of the job live inside this directory: "
            f"{', '.join(inside)}. Keep inputs outside the job directory, or use another workdir."
        )
    stay = {REPLACED_DIR, RUN_LOCK, SMOKE_LOCK}
    items = [
        p
        for p in workdir.iterdir()
        if p.name not in stay and not p.name.startswith(".build-") and p.resolve() not in keep
    ]
    n = 1
    while (workdir / REPLACED_DIR / f"run-{n}").exists():
        n += 1
    target = workdir / REPLACED_DIR / f"run-{n}"
    target.mkdir(parents=True)
    for p in sorted(items, key=lambda p: (p.name == ident.IDENTITY_FILE, p.name)):
        p.rename(target / p.name)
    return f"{REPLACED_DIR}/run-{n}"


def build_job(loaded: LoadedJob, *, force: bool = False, clear_stale: bool = False) -> BuildReport:
    """Create or refresh the job directory (CLAUDE.md §2 rules 5-6, §6).

    - A non-empty directory built from a different identity (or not built by mdjobs) is refused unless force.
    - A directory with a running `mdjobs run` (lock held) is always refused. One whose state.json says queued/running is refused,
      even with force, unless clear_stale: the user has checked squeue and the record is left over from a killed job.
    - force over a different identity first moves the whole old run to .replaced/run-N/.
    - Same identity: core files are rewritten; rendered inputs are refreshed unless the user edited them (sha256 differs from
      the manifest) -- those are kept with a warning, or replaced with a copy under .replaced/ when force.
    - job.yaml / job.resolved.yaml that were edited since the build (or not written by mdjobs) are copied to .replaced/ first.
    - Files are installed atomically and recorded in the manifest one by one, so an interrupted build can be repeated.
    - Run outputs (logs, done markers, results) are never touched.
    """
    workdir = loaded.job.workdir
    plugin, job = loaded.plugin, loaded.job
    report = BuildReport(workdir)
    new_ident = ident.compute_identity(plugin, job)
    if workdir.exists() and any(workdir.iterdir()):
        for lock_name in (RUN_LOCK, SMOKE_LOCK):
            if lock_held(workdir / lock_name):
                raise ConfigError(
                    f"{workdir}: an `mdjobs run` process holds {lock_name}; not touching the directory of a queued or running "
                    "job. Wait for it to end, or use another workdir."
                )
        ids = recorded_ids(workdir)
        listed = squeue(ids) if ids else None  # None = not asked, or squeue cannot answer
        if listed:
            shown = ", ".join(f"{i} ({s})" for i, s in listed.items())
            raise ConfigError(
                f"{workdir}: SLURM job(s) {shown} of this directory are queued or running; not touching it. Wait or scancel them."
            )
        if ids and listed is None and not clear_stale:
            raise ConfigError(
                f"{workdir}: squeue cannot be asked about SLURM job(s) {', '.join(ids)} of this directory; not touching it. "
                "Check them by hand, then use `mdjobs build ... --clear-stale`."
            )
        active, why = is_job_active(workdir / "state.json")
        if active and listed == {}:
            data = StateHandle(workdir / "state.json").data
            # a 'running' record without a job id comes from a run outside SLURM, which squeue cannot know about
            if data.get("status") == "queued" or data.get("job_id"):
                report.warnings.append(
                    f"{why}, but squeue no longer lists job(s) {', '.join(ids)}: the record is stale"
                )
                active = False
        if active and not clear_stale:
            raise ConfigError(
                f"{workdir}: {why}; not touching the directory of a queued or running job. Check `squeue`: if the job is gone "
                "(killed or crashed), run `mdjobs build ... --clear-stale`; otherwise wait for it, or use another workdir."
            )
        if active:
            report.warnings.append(f"--clear-stale: ignoring that {why}")
        old = ident.read_identity(workdir)
        if old is None and not force:
            raise ConfigError(
                f"{workdir} is not empty and was not built by mdjobs (no identity.json); refusing to write into it. "
                "Use an empty directory, or --force to build anyway (existing files are not deleted)."
            )
        if old is not None:
            diffs = ident.diff_identity(old, new_ident)
            if diffs and not force:
                raise ConfigError(ident.refusal_message(diffs, str(workdir)))
            if diffs:
                moved = _move_old_run(
                    workdir, {loaded.yaml_path.resolve()} - {(workdir / JOB_FILE).resolve()}, list(new_ident["sha256"])
                )
                report.warnings.append(
                    f"identity changed; --force given, the old run was moved to {moved}/:\n    " + "\n    ".join(diffs)
                )
    workdir.mkdir(parents=True, exist_ok=True)
    manifest_old = ident.read_manifest(workdir)

    with tempfile.TemporaryDirectory(prefix=".build-", dir=workdir) as tmp_s:
        tmp = Path(tmp_s)
        plugin.build(job, tmp)
        script = sbatch.render(job, plugin, loaded.machine, loaded.detected.name, workdir)
        (tmp / sbatch.SCRIPT_NAME).write_text(script)
        (workdir / sbatch.LOG_DIR).mkdir(exist_ok=True)  # SLURM does not create the folder of --output
        manifest_new = dict(manifest_old)
        for rel in _rendered_files(tmp):
            src, dst = tmp / rel, workdir / rel
            new_sha = ident.sha256_file(src)
            if dst.exists():
                cur = ident.sha256_file(dst)
                if cur == new_sha:
                    manifest_new[rel] = new_sha
                    continue
                if cur == manifest_old.get(rel):  # untouched since build: refresh it
                    pass
                elif force:  # hand-edited: keep a copy, then replace
                    _backup(workdir, rel)
                    report.replaced.append(rel)
                    log.warn(f"hand-edited {rel} replaced (copy in {REPLACED_DIR}/)")
                else:
                    report.kept.append(rel)
                    log.warn(
                        f"hand-edited: {rel} differs from the freshly rendered file; kept (use --force to replace)"
                    )
                    continue
            _install(src, dst)
            manifest_new[rel] = new_sha
            ident.write_manifest(workdir, manifest_new)
            report.written.append(rel)
    core_files = {
        JOB_FILE: loaded.yaml_text,
        RESOLVED_FILE: yaml.safe_dump(resolved_document(loaded), sort_keys=False),
    }
    for rel, text in core_files.items():
        dst = workdir / rel
        if dst.exists() and dst.read_text() != text and ident.sha256_file(dst) != manifest_old.get(rel):
            back_rel = _backup(workdir, rel)
            report.replaced.append(rel)
            log.warn(f"{rel} was edited since the build (or not written by mdjobs); copy saved as {back_rel}")
        atomic_write_text(dst, text)
        manifest_new[rel] = ident.sha256_file(dst)
        ident.write_manifest(workdir, manifest_new)
    ident.write_identity(workdir, new_ident)
    report.written += [JOB_FILE, RESOLVED_FILE, ident.IDENTITY_FILE, ident.MANIFEST_FILE]
    return report
