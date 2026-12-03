"""Stage types (CLAUDE.md §3.2). A method returns a list of these; the generic runner executes them.

Rules every stage follows:
- `is_done(ctx)` is decided from FILES (done markers, outputs). state.json is a report and never overrides files.
  The one exception is CheckStage, whose cached verdict lives in state.json and is re-evaluated when its fingerprint changes.
- `run(ctx)` returns a StageResult; it never calls sys.exit. The runner maps results to exit codes.
- Engine command lines are never built by hand: stages ask `ctx.engine.call(op, params, ctx)`.
"""

from __future__ import annotations

import enum
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Sequence

from . import log
from .errors import ExitCode
from .proc import EngineCall, ProcResult, run_command
from .state import StateHandle, atomic_write_text

if TYPE_CHECKING:  # pragma: no cover
    from ..engines.base import EngineAdapter


# --------------------------------------------------------------------------------------------- context
@dataclass
class StageContext:
    """Everything a stage may use. `workdir` is the run directory (<job>/dryrun for --smoke), `jobdir` the real job dir."""

    job: Any
    workdir: Path
    jobdir: Path
    machine: Any
    engines: dict[str, "EngineAdapter"]
    state: StateHandle
    smoke: bool = False
    budget_h: float | None = None  # wall-time budget of this job (machine.maxh), None = unlimited
    started: float = field(default_factory=time.monotonic)
    stop_requested: bool = False  # set by the runner on SIGTERM/SIGINT
    stop_signal: int | None = None
    local_files: dict[Path, Path] = field(default_factory=dict)  # staging: original input file -> copy in scratch

    @property
    def engine(self) -> "EngineAdapter":
        """The engine of single-engine methods."""
        if len(self.engines) != 1:
            raise RuntimeError(f"ctx.engine is ambiguous with engines {sorted(self.engines)}: use ctx.engines[name]")
        return next(iter(self.engines.values()))

    def path(self, rel: str | os.PathLike) -> Path:
        return self.workdir / rel

    def local(self, path: Path) -> Path:
        """The file to read for an input outside the job directory (MethodPlugin.external_inputs): its scratch copy in a
        staged run, else the file itself."""
        return self.local_files.get(Path(path), Path(path))

    def exists(self, rel: str | os.PathLike) -> bool:
        return (self.workdir / rel).exists()

    def maxh_left(self) -> float | None:
        """max(0.1, MAXH - elapsed hours since the job started) (legacy formula, LEGACY_SPEC D7). None = no budget."""
        if self.budget_h is None:
            return None
        return max(0.1, self.budget_h - (time.monotonic() - self.started) / 3600.0)

    def run(self, call: EngineCall, *, watch=None, timeout: float | None = None) -> ProcResult:
        env: dict[str, str] = {}
        for name in sorted(self.engines):  # EngineAdapter.env(); EngineCall.env takes precedence (run_command)
            env.update(self.engines[name].env())
        return run_command(
            call,
            rundir=self.workdir,
            commands_log=self.workdir / "commands.log",
            env=env,
            watch=watch,
            timeout=timeout,
            stop_signal=lambda: self.stop_signal if self.stop_requested else None,
        )


# --------------------------------------------------------------------------------------------- results
class Status(str, enum.Enum):
    DONE = "done"
    SKIPPED = "skipped"
    STOP = "stop"  # a CheckStage verdict: exit_code (3)
    EXTEND = "extend"  # a CheckStage asks for more stages before it is evaluated again
    WALLTIME = "walltime"  # budget reached, checkpoint written: exit 4
    INTERRUPTED = "interrupted"  # a signal arrived; exit_code says 4 (resumable) or 1
    FAILED = "failed"  # exit_code (1)


@dataclass
class StageResult:
    status: Status
    exit_code: int = 0
    message: str = ""
    insert: list["Stage"] = field(default_factory=list)

    @classmethod
    def done(cls, message: str = "") -> "StageResult":
        return cls(Status.DONE, 0, message)

    @classmethod
    def skipped(cls, message: str = "") -> "StageResult":
        return cls(Status.SKIPPED, 0, message)

    @classmethod
    def failed(cls, message: str, exit_code: int = ExitCode.ERROR) -> "StageResult":
        return cls(Status.FAILED, int(exit_code), message)


class DecisionKind(str, enum.Enum):
    DONE = "done"
    RETRY = "retry"
    FAIL = "fail"


@dataclass
class Decision:
    """What an EngineStage does after one engine call (`on_result`). RETRY re-runs with `call` (e.g. the Amber box restart)."""

    kind: DecisionKind
    call: EngineCall | None = None
    message: str = ""

    @classmethod
    def done(cls) -> "Decision":
        return cls(DecisionKind.DONE)

    @classmethod
    def retry(cls, call: EngineCall, message: str = "") -> "Decision":
        return cls(DecisionKind.RETRY, call, message)

    @classmethod
    def fail(cls, message: str) -> "Decision":
        return cls(DecisionKind.FAIL, None, message)


@dataclass
class Marker:
    """Done marker of a stage. kind 'touch': the runner creates an empty file after success (Amber NAME.done).
    kind 'output': the file is produced by the engine and its existence means done (GROMACS <stage>.gro)."""

    path: str
    kind: str = "touch"

    def exists(self, ctx: StageContext) -> bool:
        return ctx.exists(self.path)

    def set(self, ctx: StageContext) -> None:
        if self.kind == "touch":
            atomic_write_text(ctx.path(self.path), "")


# --------------------------------------------------------------------------------------------- base
class Stage:
    """Base class. Subclasses set `kind` and implement is_done/run."""

    kind: ClassVar[str] = "stage"
    reserved: ClassVar[bool] = False
    name: str

    def is_done(self, ctx: StageContext) -> bool:
        raise NotImplementedError

    def run(self, ctx: StageContext) -> StageResult:
        raise NotImplementedError

    def declared_outputs(self, ctx: StageContext) -> list[str]:
        """Files (relative to the run dir) that must exist once the stage is done. Used by conformance test 3."""
        return []

    def describe(self) -> str:
        return f"{self.kind} {self.name}"


def _missing(ctx: StageContext, paths: Sequence[str]) -> list[str]:
    return [p for p in paths if not ctx.exists(p)]


def _interrupted(ctx: StageContext, resumable: bool) -> StageResult:
    code = ExitCode.WALLTIME if resumable else ExitCode.ERROR
    return StageResult(Status.INTERRUPTED, int(code), f"interrupted by signal {ctx.stop_signal}")


# --------------------------------------------------------------------------------------------- EngineStage
@dataclass
class EngineStage(Stage):
    """One engine call with declared inputs, outputs and a done marker.

    build_call(ctx) -> EngineCall   built through ctx.engine.call(...)
    on_result(ctx, result, attempt) -> Decision   optional: sanity checks, Amber box restarts (RETRY with a new call)
    watch = (interval_s, fn(ctx, proc) -> bool)   optional watchdog; True kills the engine (legacy `****` watchdog). It runs in a
                                                  thread: read files under ctx.workdir, do not write state
    """

    name: str
    build_call: Callable[[StageContext], EngineCall]
    marker: Marker
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    on_result: Callable[[StageContext, ProcResult, int], Decision] | None = None
    watch: tuple[float, Callable] | None = None
    max_attempts: int = 20
    kind: ClassVar[str] = "engine"

    def is_done(self, ctx: StageContext) -> bool:
        return self.marker.exists(ctx)

    def declared_outputs(self, ctx: StageContext) -> list[str]:
        return list(self.outputs) + [self.marker.path]

    def _bound_watch(self, ctx: StageContext):
        if self.watch is None:
            return None
        interval, fn = self.watch
        return interval, lambda proc: fn(ctx, proc)

    def run(self, ctx: StageContext) -> StageResult:
        miss = _missing(ctx, self.inputs)
        if miss:
            return StageResult.failed(
                f"{self.name}: missing input file(s): {', '.join(miss)} (check the earlier stages' outputs)"
            )
        call = self.build_call(ctx)
        for attempt in range(self.max_attempts):
            if ctx.stop_requested:  # never start an engine after a stop request
                return _interrupted(ctx, resumable=False)
            res = ctx.run(call, watch=self._bound_watch(ctx))
            if ctx.stop_requested:
                return _interrupted(ctx, resumable=False)
            if self.on_result:
                dec = self.on_result(ctx, res, attempt)
            elif res.ok:
                dec = Decision.done()
            else:
                tail = f"; see {call.stdout}" if call.stdout else ""
                dec = Decision.fail(f"{self.name}: engine exited with rc={res.rc}{tail}")
            if dec.kind is DecisionKind.RETRY and dec.call is not None:
                call = dec.call
                continue
            if dec.kind is DecisionKind.FAIL:
                return StageResult.failed(dec.message or f"{self.name}: failed")
            miss = _missing(ctx, self.outputs)
            if miss:
                return StageResult.failed(f"{self.name}: engine finished but did not write: {', '.join(miss)}")
            self.marker.set(ctx)
            return StageResult.done()
        return StageResult.failed(f"{self.name}: gave up after {self.max_attempts} attempts")


# --------------------------------------------------------------------------------------------- SegmentedStage
@dataclass
class SegmentedStage(Stage):
    """Repeats an engine stage until a target length, resumable per segment: NAME_001, NAME_002, ...

    total        target length (any unit the method uses, usually ns) or a callable(ctx) -> number
    segment_size length of one segment, same unit
    segment(ctx, k, size) -> EngineStage   builds segment k (1-based); it must be a pure function of (job, k, size)
                                           so that a re-run or an extension reproduces the same inputs and seeds
    A longer `total` (a longer YAML length, or a CheckStage extension) simply adds segments; finished ones are skipped.
    A finished segment is never completed, even if it was shorter than a full one (legacy behaviour). The length each segment
    was run with is recorded in state.json, so `simulated()` reports the truth and the runner warns (`shortfall()`).
    """

    name: str
    total: float | Callable[[StageContext], float]
    segment_size: float
    segment: Callable[[StageContext, int, float], EngineStage]
    kind: ClassVar[str] = "segmented"

    def _total(self, ctx: StageContext) -> float:
        return float(self.total(ctx) if callable(self.total) else self.total)

    def plan(self, ctx: StageContext) -> list[tuple[int, float]]:
        total = self._total(ctx)
        n = max(0, math.ceil(total / self.segment_size - 1e-9))
        out = []
        for k in range(1, n + 1):
            out.append((k, round(min(self.segment_size, total - (k - 1) * self.segment_size), 9)))
        return out

    def segments(self, ctx: StageContext) -> list[EngineStage]:
        return [self.segment(ctx, k, size) for k, size in self.plan(ctx)]

    def is_done(self, ctx: StageContext) -> bool:
        return all(s.is_done(ctx) for s in self.segments(ctx))

    def declared_outputs(self, ctx: StageContext) -> list[str]:
        return [o for s in self.segments(ctx) for o in s.declared_outputs(ctx)]

    @staticmethod
    def _recorded(ctx: StageContext, name: str) -> float | None:
        return ctx.state.data["stages"].get(name, {}).get("length")

    def simulated(self, ctx: StageContext) -> float:
        """The length actually run by the finished segments (the planned size where state.json has no record)."""
        planned = dict(self.plan(ctx))
        total, k = 0.0, 1
        while True:
            size = planned.get(k, self.segment_size)
            seg = self.segment(ctx, k, size)
            if not seg.is_done(ctx):
                return round(total, 9)
            recorded = self._recorded(ctx, seg.name)
            total += size if recorded is None else recorded
            k += 1

    def shortfall(self, ctx: StageContext) -> str | None:
        """A warning when finished segments were shorter than the current plan wants them to be, else None."""
        short = []
        for k, size in self.plan(ctx):
            seg = self.segment(ctx, k, size)
            recorded = self._recorded(ctx, seg.name)
            if seg.is_done(ctx) and recorded is not None and recorded < size - 1e-9:
                short.append(f"{seg.name} was run with {recorded:g} of {size:g}")
        if not short:
            return None
        return (
            f"{self.name}: {'; '.join(short)}. A finished segment is not completed (legacy behaviour): "
            f"requested {self._total(ctx):g}, simulated {self.simulated(ctx):g}"
        )

    def run(self, ctx: StageContext) -> StageResult:
        for (_, size), seg in zip(self.plan(ctx), self.segments(ctx), strict=True):
            if seg.is_done(ctx):
                log.skip(f"{seg.name} (done)")
                continue
            if ctx.stop_requested:
                return _interrupted(ctx, resumable=False)
            log.run(seg.name)
            # recorded before the launch, so a kill right after the done marker cannot lose it
            ctx.state.set_stage(seg.name, "running", length=size)
            res = seg.run(ctx)
            if res.status not in (Status.DONE, Status.SKIPPED):
                return res
            ctx.state.set_stage(seg.name, "done", rc=0)
        return StageResult.done()


# --------------------------------------------------------------------------------------------- CheckpointedStage
@dataclass
class CheckpointedStage(Stage):
    """One long engine run continued from checkpoints with a wall-time budget (OPES prod, unbiased).

    build_call(ctx, resuming) -> EngineCall   `resuming` is True when all `resume_files` exist; use ctx.maxh_left() for -maxh
    A wall-time stop (adapter.wall_time_stop) returns WALLTIME, which the runner turns into exit code 4.
    """

    name: str
    build_call: Callable[[StageContext, bool], EngineCall]
    marker: Marker
    resume_files: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    inputs: list[str] = field(default_factory=list)
    engine: str | None = None  # adapter name when the method uses several engines
    kind: ClassVar[str] = "checkpointed"

    def is_done(self, ctx: StageContext) -> bool:
        return self.marker.exists(ctx)

    def declared_outputs(self, ctx: StageContext) -> list[str]:
        return list(self.outputs) + [self.marker.path]

    def run(self, ctx: StageContext) -> StageResult:
        miss = _missing(ctx, self.inputs)
        if miss:
            return StageResult.failed(f"{self.name}: missing input file(s): {', '.join(miss)}")
        resuming = bool(self.resume_files) and not _missing(ctx, self.resume_files)
        call = self.build_call(ctx, resuming)
        if ctx.stop_requested:
            return _interrupted(ctx, resumable=True)
        res = ctx.run(call)
        adapter = ctx.engines[self.engine] if self.engine else ctx.engine
        if ctx.stop_requested:
            return _interrupted(ctx, resumable=True)
        if adapter.wall_time_stop(res, ctx):
            return StageResult(
                Status.WALLTIME, int(ExitCode.WALLTIME), f"{self.name}: wall-time budget reached, checkpoint written"
            )
        if not res.ok:
            tail = f"; see {call.stdout}" if call.stdout else ""
            return StageResult.failed(f"{self.name}: engine exited with rc={res.rc}{tail}")
        miss = _missing(ctx, self.outputs)
        if miss:
            return StageResult.failed(f"{self.name}: engine finished but did not write: {', '.join(miss)}")
        self.marker.set(ctx)
        return StageResult.done()


# --------------------------------------------------------------------------------------------- GenerateStage
@dataclass
class GenerateStage(Stage):
    """Python that writes inputs from earlier outputs (GaMD 09/10 inputs, plumed.dat).
    Done when all `outputs` exist. always_run=True (e.g. plumed.dat with --restart): the runner regenerates them at every start
    at which a later stage still has work to do."""

    name: str
    generate: Callable[[StageContext], None]
    outputs: list[str] = field(default_factory=list)
    inputs: list[str] = field(default_factory=list)
    always_run: bool = False
    kind: ClassVar[str] = "generate"

    def is_done(self, ctx: StageContext) -> bool:
        return bool(self.outputs) and not _missing(ctx, self.outputs)

    def declared_outputs(self, ctx: StageContext) -> list[str]:
        return list(self.outputs)

    def run(self, ctx: StageContext) -> StageResult:
        miss = _missing(ctx, self.inputs)
        if miss:
            return StageResult.failed(f"{self.name}: missing input file(s): {', '.join(miss)}")
        self.generate(ctx)
        miss = _missing(ctx, self.outputs)
        if miss:
            return StageResult.failed(f"{self.name}: did not write: {', '.join(miss)}")
        return StageResult.done()


# --------------------------------------------------------------------------------------------- CheckStage
@dataclass
class Pass:
    message: str = ""


@dataclass
class Stop:
    message: str
    exit_code: int = ExitCode.GATE_STOP


@dataclass
class Extend:
    """Run `stages` first, then evaluate this check again (gate extension)."""

    message: str
    stages: list[Stage] = field(default_factory=list)


Verdict = Pass | Stop | Extend


@dataclass
class CheckStage(Stage):
    """Python verdict: pass, stop (exit 3) or extend a previous stage.

    fingerprint(ctx) -> str   everything the verdict depends on (settings, number of finished segments, ...).
    The verdict is cached in state.json under that fingerprint: a chained job with an unchanged fingerprint exits 3 at once
    (CLAUDE.md §4) instead of parsing again; a changed fingerprint re-evaluates. Deleting state.json only costs a re-evaluation.
    """

    name: str
    check: Callable[[StageContext], Verdict]
    fingerprint: Callable[[StageContext], str]
    kind: ClassVar[str] = "check"

    def _stored(self, ctx: StageContext) -> dict | None:
        rec = ctx.state.verdict(self.name)
        return rec if rec and rec.get("fingerprint") == self.fingerprint(ctx) else None

    def is_done(self, ctx: StageContext) -> bool:
        rec = self._stored(ctx)
        return bool(rec and rec["verdict"] == "pass")

    def run(self, ctx: StageContext) -> StageResult:
        fp = self.fingerprint(ctx)
        rec = self._stored(ctx)
        if rec and rec["verdict"] == "stop":
            log.gate(f"{self.name}: stored verdict STOP (unchanged settings): {rec['message']}")
            return StageResult(Status.STOP, int(rec["exit_code"]), rec["message"])
        v = self.check(ctx)
        if isinstance(v, Pass):
            ctx.state.set_verdict(self.name, "pass", fp, v.message)
            log.gate(f"{self.name}: PASS {v.message}".rstrip())
            return StageResult.done(v.message)
        if isinstance(v, Stop):
            ctx.state.set_verdict(self.name, "stop", fp, v.message, v.exit_code)
            log.gate(f"{self.name}: STOP {v.message}")
            return StageResult(Status.STOP, int(v.exit_code), v.message)
        if isinstance(v, Extend):
            ctx.state.clear_verdict(self.name)
            log.gate(f"{self.name}: EXTEND {v.message}")
            return StageResult(Status.EXTEND, 0, v.message, insert=list(v.stages))
        raise TypeError(f"{self.name}: check() must return Pass, Stop or Extend, got {type(v).__name__}")


# --------------------------------------------------------------------------------------------- ProbeStage
@dataclass
class ProbeStage(Stage):
    """A short engine test whose result is stored in `result_file` and reused (PLUMED Gly/CV variant probe).
    try_candidate(ctx, candidate) -> bool. The first accepted candidate is written to result_file; none accepted -> failure."""

    name: str
    candidates: list[str]
    try_candidate: Callable[[StageContext, str], bool]
    result_file: str
    kind: ClassVar[str] = "probe"

    def is_done(self, ctx: StageContext) -> bool:
        p = ctx.path(self.result_file)
        return p.exists() and p.stat().st_size > 0

    def declared_outputs(self, ctx: StageContext) -> list[str]:
        return [self.result_file]

    def result(self, ctx: StageContext) -> str | None:
        p = ctx.path(self.result_file)
        return p.read_text().strip() if p.exists() else None

    def run(self, ctx: StageContext) -> StageResult:
        for cand in self.candidates:
            if ctx.stop_requested:
                return _interrupted(ctx, resumable=False)
            log.info(f"{self.name}: trying {cand}")
            ok = self.try_candidate(ctx, cand)
            if ctx.stop_requested:
                return _interrupted(ctx, resumable=False)
            if ok:
                atomic_write_text(ctx.path(self.result_file), cand + "\n")
                log.info(f"{self.name}: selected {cand}")
                return StageResult.done(cand)
        return StageResult.failed(f"{self.name}: none of the candidates worked: {', '.join(self.candidates)}")


# --------------------------------------------------------------------------------------------- reserved (interfaces only in M0)
@dataclass
class MultiWalkerStage(Stage):
    """N coupled walkers in ONE job (`gmx mdrun -multidir`, shared bias). RESERVED: interface only in M0."""

    name: str
    n_walkers: int
    walker_dirs: Callable[[StageContext], list[str]]
    build_call: Callable[[StageContext, bool], EngineCall]
    marker: Marker
    kind: ClassVar[str] = "multiwalker"
    reserved: ClassVar[bool] = True

    def is_done(self, ctx: StageContext) -> bool:
        return False

    def run(self, ctx: StageContext) -> StageResult:
        raise NotImplementedError("MultiWalkerStage is reserved (M0: interface only)")


@dataclass
class ArrayStage(Stage):
    """N independent windows/replicates as a SLURM array, then a gather step. RESERVED: interface only in M0."""

    name: str
    n_tasks: int
    build_call: Callable[[StageContext, int], EngineCall]
    gather: Stage | None = None
    kind: ClassVar[str] = "array"
    reserved: ClassVar[bool] = True

    def is_done(self, ctx: StageContext) -> bool:
        return False

    def run(self, ctx: StageContext) -> StageResult:
        raise NotImplementedError("ArrayStage is reserved (M0: interface only)")


@dataclass
class DriverStage(Stage):
    """A controller that submits and monitors sub-jobs in rounds (weighted ensemble, adaptive sampling).
    RESERVED: to be designed when first needed."""

    name: str
    controller: Callable[[StageContext], StageResult] | None = None
    kind: ClassVar[str] = "driver"
    reserved: ClassVar[bool] = True

    def is_done(self, ctx: StageContext) -> bool:
        return False

    def run(self, ctx: StageContext) -> StageResult:
        raise NotImplementedError("DriverStage is reserved (not designed yet)")


ALL_STAGE_TYPES = (
    EngineStage,
    SegmentedStage,
    CheckpointedStage,
    GenerateStage,
    CheckStage,
    ProbeStage,
    MultiWalkerStage,
    ArrayStage,
    DriverStage,
)
