"""The generic runner: executes the stage list of any method (CLAUDE.md §3.2, §4, §6).

Handles identity/hand-edit checks, skip/resume (files decide), state.json, signals, the wall-time budget and exit codes.
It knows nothing about specific methods.
"""

from __future__ import annotations

import os
import shutil
import signal
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import identity as ident
from . import log
from .errors import ConfigError, ExitCode, MdjobsError
from .jobdir import JOB_FILE, REPLACED_DIR, load_resolved, make_context
from .proc import PHASE_ENV, PHASE_RUN, forward_signal
from .stages import CheckpointedStage, GenerateStage, SegmentedStage, Stage, StageContext, StageResult, Status
from .state import IDS_KEY, RUN_LOCK, SMOKE_LOCK, RunLock

MAX_EXTENSIONS = 50  # a CheckStage that keeps extending is a bug in the method


@dataclass
class Hooks:
    """after_stage (tests) may raise a BaseException to simulate a kill between stages. on_usr1 is called on SIGUSR1,
    the end-of-allocation warning (staging copies the results)."""

    after_stage: Callable[[int, Stage], None] | None = None
    on_usr1: Callable[[], None] | None = None


def _warn_shortfall(ctx: StageContext, stage: Stage) -> None:
    if isinstance(stage, SegmentedStage) and (message := stage.shortfall(ctx)):
        log.warn(message)


class Runner:
    def __init__(
        self,
        workdir: str | Path,
        *,
        smoke: bool = False,
        allow_config_change: bool = False,
        hooks: Hooks | None = None,
        install_signals: bool = True,
        local_files: dict[Path, Path] | None = None,
    ):
        self.workdir = Path(workdir).resolve()
        self.smoke = smoke
        self.allow = allow_config_change
        self.hooks = hooks or Hooks()
        self.install_signals = install_signals
        self.local_files = dict(local_files or {})  # staging: original input file -> copy in scratch
        self.ctx: StageContext | None = None

    # ------------------------------------------------------------------------------------------ public
    def run(self) -> int:
        prev_phase = os.environ.get(PHASE_ENV)
        os.environ[PHASE_ENV] = PHASE_RUN
        old_handlers = self._install_signals() if self.install_signals else {}
        try:
            return int(self._run())
        except MdjobsError as e:
            log.error(f"error: {e}")
            return int(e.exit_code)
        finally:
            for sig, h in old_handlers.items():
                signal.signal(sig, h)
            if prev_phase is None:
                os.environ.pop(PHASE_ENV, None)
            else:
                os.environ[PHASE_ENV] = prev_phase

    # ------------------------------------------------------------------------------------------ internals
    def _install_signals(self) -> dict:
        import threading

        if threading.current_thread() is not threading.main_thread():
            return {}
        old = {}

        def on_stop(signum, _frame):
            if self.ctx:
                self.ctx.stop_requested = True
                self.ctx.stop_signal = signum
            log.warn(f"signal {signum} received: asking the engine to stop and finishing cleanly")
            forward_signal(signum)

        def on_usr1(signum, _frame):
            if not self.hooks.on_usr1:
                log.warn("SIGUSR1 received (end-of-allocation warning): the job runs in place, nothing to copy")
                return
            try:
                self.hooks.on_usr1()
            except Exception as e:  # never let the copy of the results stop the run
                log.error(f"error while handling SIGUSR1: {type(e).__name__}: {e}")

        for sig, h in ((signal.SIGTERM, on_stop), (signal.SIGINT, on_stop), (signal.SIGUSR1, on_usr1)):
            old[sig] = signal.signal(sig, h)
        return old

    def _check_identity(self, rj) -> None:
        stored = ident.read_identity(self.workdir)
        if stored is None:
            raise ConfigError(
                f"{self.workdir}/identity.json is missing: this directory was not built by `mdjobs build` "
                "(or the file was deleted). Rebuild with `mdjobs build JOB.yaml --force`."
            )
        current = ident.compute_identity(rj.plugin, rj.job)
        diffs = ident.diff_identity(stored, current)
        if diffs:
            if not self.allow:
                raise ConfigError(ident.refusal_message(diffs, str(self.workdir)))
            log.warn("identity changed, continuing because of --allow-config-change:\n    " + "\n    ".join(diffs))
            if not self.smoke:  # a smoke run never touches the real run
                ident.write_identity(self.workdir, current)
        for rel in ident.hand_edited(self.workdir):
            effect = "it takes effect only after `mdjobs build`" if rel == JOB_FILE else "using the file as it is"
            log.warn(f"hand-edited: {rel} (sha256 differs from the one recorded at build time; {effect})")

    def _prepare_smoke(self) -> None:
        """--smoke works in <workdir>/dryrun and never touches the real run. Every smoke run starts fresh from a copy of the
        current inputs; the previous one is moved (not deleted) to .replaced/dryrun-N."""
        rundir = self.workdir / "dryrun"
        if rundir.exists():
            keep = self.workdir / REPLACED_DIR
            n = 1
            while (keep / f"dryrun-{n}").exists():
                n += 1
            keep.mkdir(parents=True, exist_ok=True)
            rundir.rename(keep / f"dryrun-{n}")
            log.dry(f"previous smoke run moved to {REPLACED_DIR}/dryrun-{n}")
        if (self.workdir / "inputs").is_dir():
            shutil.copytree(self.workdir / "inputs", rundir / "inputs")

    def _run(self) -> int:
        rj = load_resolved(self.workdir)  # first: never create a lock file outside a job directory
        lock = RunLock(self.workdir / (SMOKE_LOCK if self.smoke else RUN_LOCK))
        if not lock.acquire():
            raise MdjobsError(
                f"{self.workdir}: another `mdjobs run{' --smoke' if self.smoke else ''}` is working in this directory "
                f"(it holds {lock.path.name}). Wait for it to end or cancel it (check `squeue`)."
            )
        try:
            return self._run_locked(rj)
        finally:
            lock.release()

    def _run_locked(self, rj) -> int:
        self._check_identity(rj)
        if self.smoke:
            self._prepare_smoke()
        from ..engines import get_adapter

        engines = {}
        for eng in sorted(rj.plugin.engines):
            engines[eng] = get_adapter(eng, rj.machine)
        ctx = self.ctx = make_context(rj, smoke=self.smoke, engines=engines)
        ctx.local_files = self.local_files
        tag = log.dry if self.smoke else log.info
        tag(
            f"job {rj.job.name}: method {rj.plugin.name} v{rj.plugin.version}, machine {rj.machine_name}, "
            f"run directory {ctx.workdir}"
        )
        stages = list(rj.plugin.stages(rj.job))
        for st in stages:
            if st.reserved:
                raise ConfigError(
                    f"stage '{st.name}' is a {st.kind} stage; that stage type is reserved (interface only in this version)"
                )
        names = [s.name for s in stages]
        if len(set(names)) != len(names):
            raise ConfigError(f"method '{rj.plugin.name}' returned duplicate stage names: {names}")
        job_id = os.environ.get("SLURM_JOB_ID")
        if job_id and job_id not in ctx.state.data.setdefault(IDS_KEY, []):
            ctx.state.data[IDS_KEY].append(job_id)  # also for a job submitted by hand: build and status ask squeue
        ctx.state.mark_running(job=rj.job.name, method=rj.plugin.name, machine=rj.machine_name, job_id=job_id)
        try:
            for adapter in engines.values():
                adapter.preflight(ctx)
            code = self._loop(ctx, stages)
        except BaseException as e:
            if isinstance(e, Exception):
                if not isinstance(e, MdjobsError):
                    traceback.print_exc(file=sys.stderr)
                code = e.exit_code if isinstance(e, MdjobsError) else ExitCode.ERROR
                log.error(f"error: {e}")
                ctx.state.finish("failed", code)
                return code
            raise  # SystemExit / KeyboardInterrupt / simulated kills: leave state.json as it is
        status = {0: "finished", 3: "stopped", 4: "walltime"}.get(int(code), "failed")
        if ctx.stop_requested and code != 0:
            status = "interrupted"
        ctx.state.finish(status, code)
        return code

    def _loop(self, ctx: StageContext, stages: list[Stage]) -> int:
        i, extensions = 0, 0
        while i < len(stages):
            stage = stages[i]
            if ctx.stop_requested:
                return ExitCode.WALLTIME if isinstance(stage, CheckpointedStage) else ExitCode.ERROR
            done = stage.is_done(ctx)
            if done and isinstance(stage, GenerateStage) and stage.always_run:
                done = all(s.is_done(ctx) for s in stages[i + 1 :])  # regenerate while later stages have work
            if done:
                log.skip(f"{stage.name} (done)")
                _warn_shortfall(ctx, stage)
                if ctx.state.stage(stage.name).get("status") != "done":
                    ctx.state.set_stage(stage.name, "done", rc=0, note="found done on disk")
                i += 1
                continue
            log.run(f"{stage.name}  [{stage.kind}]")
            ctx.state.set_stage(stage.name, "running", kind=stage.kind)
            result: StageResult = stage.run(ctx)
            if result.status in (Status.DONE, Status.SKIPPED):
                _warn_shortfall(ctx, stage)
                ctx.state.set_stage(stage.name, "done", rc=0)
                if self.hooks.after_stage:
                    self.hooks.after_stage(i, stage)
                i += 1
            elif result.status is Status.EXTEND:
                extensions += 1
                if extensions > MAX_EXTENSIONS or not result.insert:
                    log.error(
                        f"error: {stage.name} asked to extend {extensions} times"
                        + (" without giving stages" if not result.insert else "")
                        + "; stopping"
                    )
                    ctx.state.set_stage(stage.name, "failed", rc=1)
                    return ExitCode.ERROR
                stages[i:i] = result.insert  # the check runs again after the inserted stages
                for st in result.insert:
                    if st.reserved:
                        raise ConfigError(f"{stage.name} extended with a reserved {st.kind} stage '{st.name}'")
                if self.hooks.after_stage:
                    self.hooks.after_stage(i, stage)
            else:
                ctx.state.set_stage(stage.name, result.status.value, rc=int(result.exit_code), message=result.message)
                if result.message:
                    log.error(result.message)
                return int(result.exit_code)
        log.info("all stages finished")
        return ExitCode.OK
