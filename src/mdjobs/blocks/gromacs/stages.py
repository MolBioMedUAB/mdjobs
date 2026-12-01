"""The GROMACS stages (port of run_opes_gmx.sh): the preparation chain em1 ... equil, and a PLUMED run (an unbiased
monitor run, then production) with its variant probe.

Done tests are file-based as in the legacy driver: a stage is done when its .gro is complete, production when .prod_done
exists. A stage resumes from its .cpt. mdrun writes the final coordinates only after the last step, so a run stopped early by
a signal or -maxh leaves no .gro; should one appear all the same, it is renamed (a guard, not expected to act).

What is not in the legacy driver (docs/DEVIATIONS.md 38-42): a longer production length extends the existing prod.tpr; files
that a fresh start would overwrite are moved to .replaced/; a tpr that grompp warned about too often is not kept, and one whose
check did not finish is made again."""

from __future__ import annotations

import os
import re
import shutil
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from ...core import log
from ...core.errors import ConfigError, ExitCode
from ...core.identity import sha256_file
from ...core.stages import (
    CheckpointedStage,
    Decision,
    EngineStage,
    GenerateStage,
    Marker,
    ProbeStage,
    Stage,
    StageContext,
    StageResult,
    Status,
)
from ...core.state import atomic_write_text
from . import grompp as warnings_policy
from . import site_report
from .config import SiteReportConfig
from .mdp import Lengths, steps, template_dt
from .topology import gro_complete

LEGACY_MAXH = 23.3  # hours, when neither the job nor the machine gives a budget
PRODUCTION_DONE = ".prod_done"
# "<ps of prod.tpr> <ps that prod.ns asked>": lets a longer prod.ns extend the run
PRODUCTION_TARGET = ".prod_target_ps"
PRODUCTION_TARGET_NEW = ".prod_target_ps.new"  # the length of an extended tpr while it is being installed
EXTENDED_TPR = "prod_extended.tpr"
VARIANT_FILE = "plumed_variant.txt"
PLUMED_FILE = "plumed.dat"
HILLS_RECORD = ".hills_checkpoint"  # HILLS and the checkpoint as the last cleanly stopped job left them
PROBE_DIR = "ptest"
SMOKE_LENGTHS = Lengths(
    em1_steps=100, em2_steps=100, heat_ps=2, dens_ps=2, ca_ps=2, equil_ns=0.02, unbiased_ns=0.02, prod_ns=0.02
)


@dataclass(frozen=True)
class GromacsRun:
    """What every GROMACS stage of a job needs. Paths are relative to the run directory."""

    top: str
    gro: str
    ndx: str
    allowed_warnings: tuple[str, ...]
    maxwarn: int
    gpu_flags: tuple[str, ...]
    plumed_threads: int
    maxh: float | None  # None = the machine's budget
    production_ps: float
    site_report: SiteReportConfig | None = None


def production_ps(ctx: StageContext, run: GromacsRun) -> float:
    return SMOKE_LENGTHS.prod_ns * 1000 if ctx.smoke else run.production_ps


def hours_left(ctx: StageContext, run: GromacsRun) -> float:
    """max(0.1, budget - hours since the job started) (LEGACY_SPEC D7)."""
    budget = run.maxh if run.maxh is not None else (ctx.budget_h if ctx.budget_h is not None else LEGACY_MAXH)
    return max(0.1, budget - (time.monotonic() - ctx.started) / 3600.0)


# --------------------------------------------------------------------------------------------- helpers
def smoke_mdp(path: Path, stage: str) -> None:
    """Shorten the mdp copy of a smoke run (dryrun/inputs only)."""
    text = path.read_text()
    s = SMOKE_LENGTHS
    if stage in ("em1", "em2"):
        n = s.em1_steps
    else:
        ps = {
            "heat": s.heat_ps,
            "density": s.dens_ps,
            "calpha": s.ca_ps,
            "equil": s.equil_ns * 1000,
            "unbiased": s.unbiased_ns * 1000,
            "prod": s.prod_ns * 1000,
        }[stage]
        n = steps(ps, template_dt(text, path.name))
    text = re.sub(r"(?m)^(\s*nsteps\s*=\s*)[^\s;]+", rf"\g<1>{n}", text)
    if stage == "heat":
        times = f"0 {0.8 * s.heat_ps:g} {s.heat_ps:g}"
        text = re.sub(r"(?m)^(\s*annealing[-_]time\s*=\s*)[0-9.eE+\- ]+", rf"\g<1>{times}", text)
    atomic_write_text(path, text)


def move_aside(ctx: StageContext, names: Sequence[str], label: str, why: str) -> None:
    """Keep files that the next engine call would overwrite, under .replaced/<label>-N/."""
    present = [n for n in names if ctx.exists(n)]
    if not present:
        return
    n = 1
    while ctx.exists(f".replaced/{label}-{n}"):
        n += 1
    target = ctx.path(f".replaced/{label}-{n}")
    target.mkdir(parents=True)
    for name in present:
        ctx.path(name).rename(target / name)
    log.warn(f"{why}; moved to .replaced/{label}-{n}/: {', '.join(present)}")


def discard_cut_off(ctx: StageContext, name: str, since: float) -> None:
    """Guard: a .gro written by a run that was cut off must not mark the stage done. mdrun is not expected to write one
    (final coordinates only when the last step is reached)."""
    gro = ctx.path(f"{name}.gro")
    if gro.exists() and gro.stat().st_mtime >= since - 1:
        os.replace(gro, ctx.path(f"{name}.gro.interrupted"))
        log.warn(f"{name}: the run was cut off; its {name}.gro was renamed to {name}.gro.interrupted")


def report(ctx: StageContext, run: GromacsRun, name: str) -> None:
    if run.site_report is None or not ctx.exists(name):
        return
    try:
        log.info(site_report.line(ctx.path(name), run.site_report))
    except ConfigError as e:
        log.warn(f"site report of {name}: {e}")


def _interrupted(ctx: StageContext) -> StageResult:
    return StageResult(Status.INTERRUPTED, int(ExitCode.ERROR), f"interrupted by signal {ctx.stop_signal}")


def grompp_log(name: str) -> str:
    return f"grompp_check_{name}.log"


def tpr_ready(ctx: StageContext, name: str) -> bool:
    """NAME.tpr exists and passed the warning check. The check log is removed only after the check passed, so a log left
    next to the .tpr means the job stopped between grompp and the check: that .tpr is made again."""
    return ctx.exists(f"{name}.tpr") and not ctx.exists(grompp_log(name))


def grompp(ctx: StageContext, run: GromacsRun, name: str, conf: str, ref: str | None, cpt: str | None):
    """grompp for stage `name` with the legacy warning policy. None on success, else the StageResult to return."""
    mdp = f"inputs/{name}.mdp"
    missing = [f for f in (mdp, conf, cpt, run.top, run.ndx) if f and not ctx.exists(f)]
    if missing:
        return StageResult.failed(f"grompp {name}: missing input file(s): {', '.join(missing)}")
    if ctx.smoke:
        smoke_mdp(ctx.path(mdp), name)
    log_file = grompp_log(name)
    if ctx.exists(log_file) and ctx.exists(f"{name}.tpr"):
        log.info(f"{name}.tpr was never checked ({log_file} is left from an interrupted grompp): grompp runs again")
        ctx.path(f"{name}.tpr").unlink()  # before its marker, so that a kill here cannot leave it looking checked
    ctx.path(log_file).unlink(missing_ok=True)
    params = {"label": f"grompp_{name}", "mdp": mdp, "conf": conf, "ref": ref, "cpt": cpt, "log": log_file}
    params |= {"top": run.top, "ndx": run.ndx, "tpr": f"{name}.tpr"}
    if ctx.stop_requested:
        return _interrupted(ctx)
    result = ctx.run(ctx.engine.call("grompp", params, ctx))
    if ctx.stop_requested:
        return _interrupted(ctx)
    text = ctx.path(log_file).read_text(errors="replace") if ctx.exists(log_file) else ""
    if not result.ok:
        print(text[-4000:], flush=True)
        return StageResult.failed(f"grompp {name} failed (rc={result.rc}); see {log_file}")
    verdict = warnings_policy.check(text, run.allowed_warnings, run.maxwarn)
    for line in verdict.shown:
        log.info(line)
    if not verdict.ok:
        print(text, flush=True)
        if ctx.exists(f"{name}.tpr"):
            os.replace(ctx.path(f"{name}.tpr"), ctx.path(f"{name}.tpr.rejected"))
        return StageResult.failed(
            f"grompp {name} gave {verdict.warnings} warnings, {verdict.accepted} accepted (known warnings: {verdict.named}). "
            f"Full output in {log_file}; engine.maxwarn or system.allowed_grompp_warnings override"
        )
    if verdict.named:
        log.info(f"grompp: accepted {verdict.named} known warning(s): {', '.join(run.allowed_warnings)}")
    ctx.path(log_file).unlink(missing_ok=True)
    return None


# --------------------------------------------------------------------------------------------- preparation chain
@dataclass
class GmxStage(EngineStage):
    """grompp (when NAME.tpr is missing) and mdrun, resumable from NAME.cpt."""

    run_info: GromacsRun | None = None
    conf: str = ""  # grompp -c and -r
    cpt_in: str | None = None  # grompp -t

    def is_done(self, ctx: StageContext) -> bool:
        return gro_complete(ctx.path(f"{self.name}.gro"))

    def run(self, ctx: StageContext) -> StageResult:
        if not tpr_ready(ctx, self.name):
            problem = grompp(ctx, self.run_info, self.name, self.conf, self.conf, self.cpt_in)
            if problem:
                return problem
        started = time.time()
        result = super().run(ctx)
        if result.status is Status.INTERRUPTED:
            discard_cut_off(ctx, self.name, started)
        elif result.status is Status.DONE:
            report(ctx, self.run_info, f"{self.name}.gro")
        return result


def gmx_stage(run: GromacsRun, name: str, conf: str, cpt_in: str | None = None, minimisation: bool = False) -> GmxStage:
    def call(ctx: StageContext):
        params = {"label": name, "name": name, "cpi": f"{name}.cpt" if ctx.exists(f"{name}.cpt") else None}
        if not minimisation:
            params |= {"checkpoint": True, "gpu_flags": run.gpu_flags}
        return ctx.engine.call("mdrun", params, ctx)

    def verdict(ctx: StageContext, result, attempt):
        if result.ok:
            return Decision.done()
        return Decision.fail(f"{name}: mdrun failed (rc={result.rc}); see {name}.log and the job log")

    return GmxStage(
        name=name,
        build_call=call,
        marker=Marker(f"{name}.gro", kind="output"),
        inputs=[f"{name}.tpr"],
        outputs=[f"{name}.gro"],
        on_result=verdict,
        run_info=run,
        conf=conf,
        cpt_in=cpt_in,
    )


def preparation_chain(run: GromacsRun) -> list[Stage]:
    """em1 -> em2 -> heat -> density -> calpha -> equil (LEGACY_SPEC D3)."""
    return [
        gmx_stage(run, "em1", run.gro, minimisation=True),
        gmx_stage(run, "em2", "em1.gro", minimisation=True),
        gmx_stage(run, "heat", "em2.gro"),
        gmx_stage(run, "density", "heat.gro", "heat.cpt"),
        gmx_stage(run, "calpha", "density.gro", "density.cpt"),
        gmx_stage(run, "equil", "calpha.gro", "calpha.cpt"),
    ]


# --------------------------------------------------------------------------------------------- start from a finished run
def start_files_stage(prefix: str) -> GenerateStage:
    """from_state: put the start files that build stored in inputs/start/ next to the run (never overwriting)."""
    names = [f"{prefix}.gro", f"{prefix}.cpt", VARIANT_FILE]

    def copy(ctx: StageContext) -> None:
        for name in names:
            if not ctx.exists(name):
                tmp = ctx.path(f".{name}.tmp")
                shutil.copyfile(ctx.path(f"inputs/start/{name}"), tmp)
                os.replace(tmp, ctx.path(name))

    return GenerateStage(
        name="from_state", generate=copy, outputs=names, inputs=[f"inputs/start/{name}" for name in names]
    )


# --------------------------------------------------------------------------------------------- PLUMED runs
PlumedWriter = Callable[[StageContext, str, str, str, bool, str], None]
"""write(ctx, directory, gly_name, cv_argument, restart, mode) with mode 'probe', 'monitor' or 'production': writes
plumed.dat (and whatever it needs) into `directory`, a path relative to the run directory."""


def read_variant(ctx: StageContext) -> tuple[str, str]:
    parts = ctx.path(VARIANT_FILE).read_text().split()
    if len(parts) != 2:
        raise ConfigError(f"{VARIANT_FILE} must contain '<Gly H name> <CV argument>', not {parts}")
    return parts[0], parts[1]


def _no_plumed(ctx: StageContext) -> StageResult | None:
    if getattr(ctx.engine, "plumed_enabled", False):
        return None
    return StageResult.failed("this GROMACS build has no -plumed option (gmx --version does not report PLUMED support)")


@dataclass
class VariantProbe(ProbeStage):
    """Which Gly hydrogen name and CV argument this PLUMED build accepts: a two-step mdrun per candidate (LEGACY_SPEC D6)."""

    def run(self, ctx: StageContext) -> StageResult:
        problem = _no_plumed(ctx)
        if problem:
            return problem
        result = super().run(ctx)
        if result.status is Status.FAILED:
            result.message += f"; see {PROBE_DIR}/log_*.txt, and check that this build has PLUMED support (gmx mdrun -h shows -plumed)"
        return result


def variant_probe(run: GromacsRun, writer: PlumedWriter, candidates: Sequence[str], tpr: str) -> VariantProbe:
    def attempt(ctx: StageContext, candidate: str) -> bool:
        gly, arg = candidate.split()
        directory = ctx.path(PROBE_DIR)
        directory.mkdir(exist_ok=True)
        for name in ("COLVAR", "Kernels.data", "State.data", "HILLS"):  # written by an earlier probe
            (directory / name).unlink(missing_ok=True)
        writer(ctx, PROBE_DIR, gly, arg, False, "probe")
        shutil.copyfile(ctx.path(tpr), directory / "ptest.tpr")
        log_name = f"log_{gly}_{arg}.txt"
        (directory / log_name).unlink(missing_ok=True)
        params = {"label": "ptest", "log": log_name, "plumed_threads": run.plumed_threads}
        result = ctx.run(ctx.engine.call("probe", params, ctx))
        colvar = directory / "COLVAR"
        ok = result.ok and colvar.is_file() and colvar.stat().st_size > 0
        if not ok:
            log.info(f"  variant {candidate} rejected (see {PROBE_DIR}/{log_name})")
        return ok

    return VariantProbe(
        name="plumed_variant", candidates=list(candidates), try_candidate=attempt, result_file=VARIANT_FILE
    )


@dataclass
class GromppStage(EngineStage):
    """The .tpr of a PLUMED run. Done when it exists, or when the run it feeds is already finished (the legacy driver skips
    both then; a restored directory has no unbiased.tpr)."""

    run_info: GromacsRun | None = None
    tpr_name: str = ""
    source: Callable[[StageContext], str] | None = None  # prefix of the start .gro/.cpt
    downstream: Stage | None = None
    before: Callable[[StageContext], None] | None = None  # runs first, so that a kill cannot lose what it records

    def is_done(self, ctx: StageContext) -> bool:
        return self.downstream.is_done(ctx) or tpr_ready(ctx, self.tpr_name)

    def declared_outputs(self, ctx: StageContext) -> list[str]:
        return [f"{self.tpr_name}.tpr"]

    def run(self, ctx: StageContext) -> StageResult:
        prefix = self.source(ctx)
        log.info(f"{self.tpr_name} starts from {prefix}.gro")
        if self.before:
            self.before(ctx)
        problem = grompp(ctx, self.run_info, self.tpr_name, f"{prefix}.gro", None, f"{prefix}.cpt")
        return problem or StageResult.done()


def grompp_stage(
    run: GromacsRun,
    name: str,
    source: Callable[[StageContext], str],
    downstream: Stage,
    before: Callable[[StageContext], None] | None = None,
) -> GromppStage:
    return GromppStage(
        name=f"grompp_{name}",
        build_call=lambda ctx: None,  # run() builds the call
        marker=Marker(f"{name}.tpr", kind="output"),
        run_info=run,
        tpr_name=name,
        source=source,
        downstream=downstream,
        before=before,
    )


def _fingerprint(ctx: StageContext, names: Sequence[str]) -> str:
    return "".join(f"{sha256_file(ctx.path(n))} {n}\n" for n in names if ctx.exists(n))


def check_hills(ctx: StageContext, name: str) -> None:
    """mdjobs cannot read a checkpoint, so it only knows that HILLS matches it after a job that stopped cleanly."""
    record = ctx.path(HILLS_RECORD)
    if record.is_file() and record.read_text() == _fingerprint(ctx, ["HILLS", f"{name}.cpt"]):
        return
    times = [x.split()[0] for x in ctx.path("HILLS").read_text().splitlines() if x.strip() and not x.startswith("#")]
    log.warn(
        f"HILLS may not match {name}.cpt (the last job did not stop cleanly): hills after the checkpoint are counted twice, "
        f"or some are missing. Last HILLS time: {times[-1] if times else 'none'}; compare with `gmx check -f {name}.cpt`."
    )


def record_hills(ctx: StageContext, name: str) -> None:
    """HILLS and the checkpoint are in step now: remember them, so that a later resume or extension does not warn."""
    if ctx.exists("HILLS"):
        atomic_write_text(ctx.path(HILLS_RECORD), _fingerprint(ctx, ["HILLS", f"{name}.cpt"]))


@dataclass
class PlumedRun(CheckpointedStage):
    """A checkpointed mdrun with PLUMED and a wall-time budget (the unbiased monitor run; production is a subclass)."""

    run_info: GromacsRun | None = None
    fresh_files: tuple[str, ...] = ()  # outputs a fresh start would overwrite or append to

    def is_done(self, ctx: StageContext) -> bool:
        return gro_complete(ctx.path(f"{self.name}.gro"))

    def complete(self, ctx: StageContext) -> bool:
        """Finished on disk: nothing left for the engine to do."""
        return self.is_done(ctx)

    def resuming(self, ctx: StageContext) -> bool:
        return all(ctx.exists(f) for f in self.resume_files)

    def run(self, ctx: StageContext) -> StageResult:
        problem = _no_plumed(ctx)
        if problem:
            return problem
        started = time.time()
        metad = "HILLS" in self.resume_files
        checkpoint = [f"{self.name}.cpt"]
        if metad and self.resuming(ctx):
            check_hills(ctx, self.name)
        before = _fingerprint(ctx, checkpoint) if metad else ""
        result = super().run(ctx)
        if result.status in (Status.INTERRUPTED, Status.WALLTIME):
            discard_cut_off(ctx, self.name, started)
            # a stopped engine that wrote a new checkpoint left HILLS in step with it
            if metad and _fingerprint(ctx, checkpoint) != before:
                record_hills(ctx, self.name)
        elif result.status is Status.DONE:
            if metad:
                record_hills(ctx, self.name)
            report(ctx, self.run_info, f"{self.name}.gro")
        return result


def _plumed_call(run: GromacsRun, name: str, fresh_files: Sequence[str]):
    def call(ctx: StageContext, resuming: bool):
        if not resuming:
            move_aside(ctx, fresh_files, name, f"{name} starts from the beginning (no complete checkpoint)")
        else:
            log.info(f"resuming {name}")
        params = {
            "label": name,
            "name": name,
            "plumed": PLUMED_FILE,
            "checkpoint": True,
            "maxh": hours_left(ctx, run),
            "cpi": f"{name}.cpt" if resuming else None,
            "gpu_flags": run.gpu_flags,
            "plumed_threads": run.plumed_threads,
        }
        return ctx.engine.call("mdrun", params, ctx)

    return call


def _engine_files(name: str) -> list[str]:
    return [f"{name}.{ext}" for ext in ("cpt", "gro", "xtc", "edr", "log")] + [f"{name}_prev.cpt"]


def unbiased_run(run: GromacsRun, extra_files: Sequence[str]) -> PlumedRun:
    fresh = _engine_files("unbiased") + list(extra_files)
    return PlumedRun(
        name="unbiased",
        build_call=_plumed_call(run, "unbiased", fresh),
        marker=Marker("unbiased.gro", kind="output"),
        resume_files=["unbiased.cpt", VARIANT_FILE],
        outputs=["unbiased.gro", "unbiased.cpt"],
        inputs=["unbiased.tpr", PLUMED_FILE],
        run_info=run,
        fresh_files=tuple(fresh),
    )


@dataclass
class ProductionRun(PlumedRun):
    """Biased production: done when .prod_done exists. A longer prod.ns than prod.tpr extends the run."""

    def record(self, ctx: StageContext) -> tuple[float, float] | None:
        """(length of prod.tpr, length prod.ns asked when it was set), both in ps. They differ after a hand edit of
        inputs/prod.mdp. None when nothing was recorded (a run directory not made by mdjobs)."""
        path = ctx.path(PRODUCTION_TARGET)
        # killed after an extended tpr was installed (prod_extended.tpr is gone) but before its length was recorded
        if ctx.exists(PRODUCTION_TARGET_NEW) and not ctx.exists(EXTENDED_TPR):
            path = ctx.path(PRODUCTION_TARGET_NEW)
        try:
            values = [float(x) for x in path.read_text().split()]
        except (OSError, ValueError):
            return None
        return (values[0], values[-1]) if values else None

    def recorded_ps(self, ctx: StageContext) -> float | None:
        """The length of prod.tpr in ps."""
        record = self.record(ctx)
        return None if record is None else record[0]

    def needs_extension(self, ctx: StageContext) -> bool:
        """prod.ns was raised since the tpr was set, and the tpr is shorter than it."""
        record = self.record(ctx)
        if record is None or not ctx.exists("prod.tpr"):
            return False
        length, asked = record
        wanted = production_ps(ctx, self.run_info)
        return wanted > asked + 1e-6 and wanted > length + 1e-6

    def is_done(self, ctx: StageContext) -> bool:
        return self.marker.exists(ctx) and not self.needs_extension(ctx)

    def complete(self, ctx: StageContext) -> bool:
        """prod.gro is written after the last step: the run ended even if the marker was not written (the runner was killed)."""
        if self.needs_extension(ctx):
            return False
        return self.marker.exists(ctx) or gro_complete(ctx.path("prod.gro"))

    def _extend(self, ctx: StageContext) -> StageResult | None:
        # finish or undo an interrupted extension first (the order of these two steps matters: see record())
        if ctx.exists(EXTENDED_TPR):  # never installed: the record of prod.tpr is still the old one
            ctx.path(PRODUCTION_TARGET_NEW).unlink(missing_ok=True)
            ctx.path(EXTENDED_TPR).unlink()
        elif ctx.exists(PRODUCTION_TARGET_NEW):  # installed: keep its length
            os.replace(ctx.path(PRODUCTION_TARGET_NEW), ctx.path(PRODUCTION_TARGET))
        recorded, wanted = self.recorded_ps(ctx), production_ps(ctx, self.run_info)
        log.info(f"prod: extending prod.tpr from {recorded / 1000:g} to {wanted / 1000:g} ns")
        params = {"label": "convert-tpr", "tpr": "prod.tpr", "extend_ps": wanted - recorded, "out": EXTENDED_TPR}
        params["log"] = "convert_tpr.log"
        result = ctx.run(ctx.engine.call("convert-tpr", params, ctx))
        if not result.ok or not ctx.exists(EXTENDED_TPR):
            return StageResult.failed(f"convert-tpr failed (rc={result.rc}); see convert_tpr.log")
        n = 1
        while ctx.exists(f"prod.tpr.prev{n}"):
            n += 1
        shutil.copyfile(ctx.path("prod.tpr"), ctx.path(f"prod.tpr.prev{n}"))  # the shorter run input is kept
        if ctx.exists("prod.gro"):
            os.replace(ctx.path("prod.gro"), ctx.path(f"prod.gro.prev{n}"))
        self.marker_path(ctx).unlink(missing_ok=True)
        # in this order, a kill at any point never extends the run twice (see record)
        atomic_write_text(ctx.path(PRODUCTION_TARGET_NEW), f"{wanted!r} {wanted!r}\n")
        os.replace(ctx.path(EXTENDED_TPR), ctx.path("prod.tpr"))
        os.replace(ctx.path(PRODUCTION_TARGET_NEW), ctx.path(PRODUCTION_TARGET))
        return None

    def marker_path(self, ctx: StageContext) -> Path:
        return ctx.path(self.marker.path)

    def run(self, ctx: StageContext) -> StageResult:
        if self.needs_extension(ctx):
            problem = self._extend(ctx)
            if problem:
                return problem
        elif self.complete(ctx):
            log.info("prod.gro is complete: production is finished")
            self.marker.set(ctx)
            if "HILLS" in self.resume_files:
                record_hills(ctx, self.name)  # the engine ended by itself; only the runner was killed
            report(ctx, self.run_info, "prod.gro")
            return StageResult.done()
        recorded, wanted = self.recorded_ps(ctx), production_ps(ctx, self.run_info)
        if recorded is not None and abs(recorded - wanted) > 0.01:
            log.warn(
                f"prod.tpr runs {recorded / 1000:g} ns, prod.ns asks for {wanted / 1000:g} ns (a hand-edited prod.mdp, or a "
                "prod.ns shortened after the tpr was made): the tpr is used as it is"
            )
        return super().run(ctx)


def production_run(
    run: GromacsRun, extra_files: Sequence[str], state_files: Sequence[str] = ("State.data",)
) -> ProductionRun:
    fresh = _engine_files("prod") + list(extra_files)
    return ProductionRun(
        name="prod",
        build_call=_plumed_call(run, "prod", fresh),
        marker=Marker(PRODUCTION_DONE),
        resume_files=["prod.cpt", *state_files, VARIANT_FILE],
        outputs=["prod.gro", "prod.cpt"],
        inputs=["prod.tpr", PLUMED_FILE],
        run_info=run,
        fresh_files=tuple(fresh),
    )


@dataclass
class PlumedInput(GenerateStage):
    """plumed.dat (and its structure file) for the run `target`, written right before it at every start."""

    target: PlumedRun | None = None

    def is_done(self, ctx: StageContext) -> bool:
        return self.target.complete(ctx)


def plumed_input(writer: PlumedWriter, target: PlumedRun, mode: str, extra_outputs: Sequence[str] = ()) -> PlumedInput:
    def generate(ctx: StageContext) -> None:
        gly, arg = read_variant(ctx)
        writer(ctx, ".", gly, arg, target.resuming(ctx), mode)

    return PlumedInput(
        name=f"plumed_{target.name}",
        generate=generate,
        outputs=[PLUMED_FILE, *extra_outputs],
        inputs=[VARIANT_FILE],
        target=target,
    )


def mdp_length_ps(path: Path) -> float | None:
    """nsteps x dt of an mdp; None when it cannot be told (no such lines, or nsteps < 0 = endless)."""
    try:
        text = path.read_text()
        nsteps = re.search(r"(?m)^\s*nsteps\s*=\s*(-?\d+)", text)
        if not nsteps or int(nsteps.group(1)) < 0:
            return None
        return int(nsteps.group(1)) * template_dt(text, path.name)
    except (OSError, ConfigError):
        return None


def record_production_length(run: GromacsRun) -> Callable[[StageContext], None]:
    """Before grompp makes prod.tpr: record the length of the mdp it will read, and what prod.ns asks."""

    def record(ctx: StageContext) -> None:
        ctx.path(PRODUCTION_TARGET_NEW).unlink(missing_ok=True)
        asked = production_ps(ctx, run)
        length = asked if ctx.smoke else mdp_length_ps(ctx.path("inputs/prod.mdp"))  # a smoke run shortens the mdp
        if length is None:
            ctx.path(PRODUCTION_TARGET).unlink(missing_ok=True)
        else:
            atomic_write_text(ctx.path(PRODUCTION_TARGET), f"{length!r} {asked!r}\n")

    return record


@dataclass(frozen=True)
class PlumedProtocol:
    """What a method gives to build its PLUMED stages."""

    writer: PlumedWriter
    candidates: tuple[str, ...]
    unbiased_files: tuple[str, ...] = ()  # files the unbiased monitor run appends to
    production_files: tuple[str, ...] = ()
    state_files: tuple[str, ...] = ("State.data",)  # what the bias needs, besides prod.cpt, to continue production
    structure_files: tuple[str, ...] = ()  # written next to plumed.dat


def plumed_stages(
    run: GromacsRun, protocol: PlumedProtocol, *, unbiased: bool, source: Callable[[StageContext], str]
) -> list[Stage]:
    """grompp, probe, plumed.dat and mdrun of the unbiased monitor run (when asked for), then the same for production."""
    stages: list[Stage] = []
    if unbiased:
        monitor = unbiased_run(run, protocol.unbiased_files)
        stages += [
            grompp_stage(run, "unbiased", lambda ctx: "equil", monitor),
            variant_probe(run, protocol.writer, protocol.candidates, "unbiased.tpr"),
            plumed_input(protocol.writer, monitor, "monitor", protocol.structure_files),
            monitor,
        ]
    production = production_run(run, protocol.production_files, protocol.state_files)
    stages.append(grompp_stage(run, "prod", source, production, record_production_length(run)))
    if not unbiased:
        stages.append(variant_probe(run, protocol.writer, protocol.candidates, "prod.tpr"))
    stages += [plumed_input(protocol.writer, production, "production", protocol.structure_files), production]
    return stages


def equilibrated_source(ctx: StageContext) -> str:
    """Production starts from the unbiased run when it was done, else from the equilibration (LEGACY_SPEC D3)."""
    return "unbiased" if ctx.exists("unbiased.gro") and ctx.exists("unbiased.cpt") else "equil"
