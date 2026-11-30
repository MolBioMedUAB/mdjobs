"""GaMD family: the 09/10 inputs (port of gamd_pipeline/scripts/gamd_inputs.py) and their stages (end of run_MD.sh).

The inputs are derived from the rendered 07 input at BUILD time (user decision) so that they are plain, hand-editable files like
the others; the frozen equilibration gamd-restart.dat is restored before every production segment."""

from __future__ import annotations

import filecmp
import math
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from ...core import log
from ...core.errors import ConfigError, MdjobsError
from ...core.plugin import SegmentedStage, Stage, StageContext
from .config import GamdConfig
from .equilibration import setup_count
from .gate import finished_segments
from .namelist import format_input, number, read_cntrl
from .render import PROD_STAGE
from .stage import AmberChain, PmemdRun

EQUIL, PROD = "09_GaMD_Equil", "10_GaMD_Prod"
FROZEN = f"{EQUIL}.gamd-restart.dat"
SEED_OFFSET = 9000
MODES = {"dual": (3, "PD"), "tot": (1, "P"), "dih": (2, "D"), "nb": (4, "P"), "dualnb": (5, "PD")}
SMOKE_EQUIL_SED = [
    (rf"{key}=[0-9]+", f"{key}={value}")
    for key, value in (
        ("ntcmd", 40),
        ("nteb", 40),
        ("ntave", 20),
        ("ntcmdprep", 20),
        ("ntebprep", 20),
        ("nstlim", 80),
        ("ntpr", 10),
        ("ntwx", 10),
        ("ntwr", 80),
    )
]
SMOKE_PROD_SED = [
    (rf"{key}=[0-9]+", f"{key}={value}")
    for key, value in (("ntave", 20), ("nstlim", 40), ("ntpr", 10), ("ntwx", 10), ("ntwr", 40))
]
SMOKE_STEPS = 40


# --------------------------------------------------------------------------------------------- inputs (build time)
@dataclass
class GamdInputs:
    equil: str
    prod: str
    ntave: int
    summary: str
    warnings: list[str] = field(default_factory=list)


def derive_gamd_inputs(
    like: str,
    natom: int,
    *,
    traj_ps: float,
    mode: str = "dual",
    sigma0p: float = 6.0,
    sigma0d: float = 6.0,
    ie: int = 1,
    ntave: int | None = None,
    cmd_aves: int = 10,
    eb_aves: int = 10,
    prep_aves: int = 2,
    ensemble: str = "nvt",
) -> GamdInputs:
    """`like` is the text of the rendered 07 input (thermostat, cutoff, output format and &ewald are taken from it)."""
    kv, tail = read_cntrl(like, f"{PROD_STAGE}.in")
    dt = float(kv["dt"])
    if dt > 0.0025:
        raise ConfigError(f"dt={dt} ps in {PROD_STAGE}.in: GaMD runs at 2 fs without HMR")
    warnings = []
    if kv.get("barostat") == "2":
        warnings.append(
            f"{PROD_STAGE}.in uses the Monte Carlo barostat; GaMD with barostat=2 is not verified (PPI/Pep-GaMD do not support it). Use md.barostat: berendsen."
        )
    ntave = ntave or -(-4 * natom // 10000) * 10000
    ntcmd, nteb, prep = cmd_aves * ntave, eb_aves * ntave, prep_aves * ntave
    if not (prep < ntcmd and prep < nteb):
        raise ConfigError(
            "gamd.prep_aves must be smaller than gamd.cmd_aves and gamd.eb_aves (prep windows shorter than ntcmd and nteb)"
        )
    igamd, boosts = MODES[mode]
    if ensemble == "nvt":
        for key in ("barostat", "taup", "pres0", "comp", "csurften", "gamma_ten", "ninterface"):
            kv.pop(key, None)
        kv["ntb"], kv["ntp"] = "1", "0"
    for key in ("ntr", "restraint_wt", "restraintmask", "nmropt"):
        kv.pop(key, None)
    kv.update({"imin": "0", "irest": "1", "ntx": "5", "ntt": "3"})
    kv["ntwx"] = str(max(1, int(round(traj_ps / dt))))
    kv["ntpr"] = str(max(1, int(round(10.0 / dt))))
    kv["ntwr"] = str(int(round(1000.0 / dt)))  # dt in ps

    def text(equil: bool) -> str:
        keys = dict(kv)
        keys["nstlim"] = (
            str(ntcmd + nteb) if equil else str((int(25000 / dt) // ntave * ntave) or ntave)
        )  # the stage overrides it
        keys.update(
            {
                "igamd": str(igamd),
                "iE": str(ie),
                "irest_gamd": "0" if equil else "1",
                "ntcmd": str(ntcmd if equil else 0),
                "nteb": str(nteb if equil else 0),
                "ntave": str(ntave),
                "ntcmdprep": str(prep if equil else 0),
                "ntebprep": str(prep if equil else 0),
            }
        )
        if "P" in boosts:
            keys["sigma0P"] = f"{float(sigma0p)}"
        if "D" in boosts:
            keys["sigma0D"] = f"{float(sigma0d)}"
        what = (
            f"cMD {ntcmd} + GaMD equilibration {nteb} steps (irest_gamd=0, writes gamd-restart.dat)"
            if equil
            else "production (irest_gamd=1, reads gamd-restart.dat), segments set by run_MD.sh"
        )
        return format_input(f"GaMD {mode} (igamd={igamd}): {what}", keys, tail)

    summary = (
        f"GaMD inputs: NATOM {natom} ntave {ntave} ntcmd {ntcmd} nteb {nteb} prep {prep} -> equilibration "
        f"{(ntcmd + nteb) * dt / 1000:.1f} ns, mode {mode} (igamd={igamd}), dt {dt} ps"
    )
    return GamdInputs(text(True), text(False), ntave, summary, warnings)


def write_gamd_inputs(inputs_dir: str | Path, natom: int, traj_ps: float, config: GamdConfig) -> GamdInputs:
    """Write inputs/09_GaMD_Equil.in and inputs/10_GaMD_Prod.in from inputs/07_Prod.in."""
    inputs_dir = Path(inputs_dir)
    result = derive_gamd_inputs(
        (inputs_dir / f"{PROD_STAGE}.in").read_text(),
        natom,
        traj_ps=traj_ps,
        mode=config.mode,
        sigma0p=config.sigma0p,
        sigma0d=config.sigma0d,
        ie=config.ie,
        cmd_aves=config.cmd_aves,
        eb_aves=config.eb_aves,
        prep_aves=config.prep_aves,
        ensemble=config.ensemble,
    )
    (inputs_dir / f"{EQUIL}.in").write_text(result.equil)
    (inputs_dir / f"{PROD}.in").write_text(result.prod)
    return result


# --------------------------------------------------------------------------------------------- production lengths
def segment_steps(prod_ns: float, seg_ns: float, dt: float, ntave: int) -> tuple[int, int]:
    """(total steps, steps per segment): both multiples of ntave (legacy awk arithmetic)."""
    per_segment = max(ntave, int(seg_ns * 1000 / dt) // ntave * ntave)
    wanted = prod_ns * 1000 / dt
    windows = int(wanted / ntave)
    if windows * ntave < wanted:
        windows += 1
    return windows * ntave, per_segment


@dataclass
class GamdSegments(SegmentedStage):
    """10_GaMD_Prod_NNN. Lengths are in MD steps and come from the rendered inputs, so they are only known inside the run
    directory: `plan` is computed there."""

    lengths: object = None  # callable(ctx) -> (total steps, steps per segment)

    def plan(self, ctx: StageContext) -> list[tuple[int, float]]:
        total, per = self.lengths(ctx)
        return [(k, min(per, total - (k - 1) * per)) for k in range(1, math.ceil(total / per) + 1)]


# --------------------------------------------------------------------------------------------- stages
def _store_log(ctx: StageContext, name: str) -> None:
    """pmemd writes gamd.log in the working directory: keep one per stage."""
    produced = ctx.path("gamd.log")
    if produced.is_file() and produced.stat().st_size > 0:
        produced.replace(ctx.path(f"{name}.gamd.log"))
    else:
        log.warn(f"{name}: no gamd.log written (is GaMD active?)")


def _prod_runs(ctx: StageContext) -> int:
    return len(finished_segments(ctx))


def _equil_run(chain: AmberChain) -> PmemdRun:
    config = chain.gamd

    def start(ctx: StageContext) -> str:
        if config.start:
            return str(config.start)
        done = finished_segments(ctx)
        if not done:
            raise MdjobsError(f"{EQUIL}: no finished {PROD_STAGE} segment to start from (or set gamd.start)")
        return f"{done[-1]}.rst7"

    def before(ctx: StageContext) -> None:
        for name in ("gamd-restart.dat", FROZEN, "gamd.log"):
            ctx.path(name).unlink(missing_ok=True)

    def after(ctx: StageContext) -> str | None:
        _store_log(ctx, EQUIL)
        produced = ctx.path("gamd-restart.dat")
        if produced.is_file() and produced.stat().st_size > 0:
            shutil.copyfile(produced, ctx.path(FROZEN))
            return None
        return f"{EQUIL}: gamd-restart.dat was not written (check {EQUIL}.out/.log; the irest_gamd=0 run must reach its last step)"

    return PmemdRun(
        chain,
        EQUIL,
        f"inputs/{EQUIL}.in",
        ordinal=lambda ctx: setup_count(chain, ctx) + _prod_runs(ctx) + 1,
        start=start,
        density_check=True,
        seed_offset=SEED_OFFSET,
        smoke_sed=list(SMOKE_EQUIL_SED),
        before=before,
        after=after,
    )


def _prod_run(chain: AmberChain, k: int, size: float) -> PmemdRun:
    name = f"{PROD}_{k:03d}"

    def before(ctx: StageContext) -> None:
        frozen = ctx.path(FROZEN)
        if not (frozen.is_file() and frozen.stat().st_size > 0):
            raise MdjobsError(f"{name}: {FROZEN} is missing: the GaMD equilibration did not write its boost parameters")
        shutil.copyfile(frozen, ctx.path("gamd-restart.dat"))  # identical boost parameters in every segment
        ctx.path("gamd.log").unlink(missing_ok=True)

    def after(ctx: StageContext) -> str | None:
        _store_log(ctx, name)
        current = ctx.path("gamd-restart.dat")
        if current.is_file() and not filecmp.cmp(current, ctx.path(FROZEN), shallow=False):
            shutil.copyfile(current, ctx.path(f"{name}.gamd-restart.dat"))
            log.info(
                f"{name}: pmemd rewrote gamd-restart.dat (copy: {name}.gamd-restart.dat); the frozen equilibration file is used for the next segment"
            )
        return None

    return PmemdRun(
        chain,
        name,
        f"inputs/{PROD}.in",
        ordinal=lambda ctx: setup_count(chain, ctx) + _prod_runs(ctx) + 1 + k,
        start=lambda ctx: f"{EQUIL}.rst7" if k == 1 else f"{PROD}_{k - 1:03d}.rst7",
        nstlim=lambda ctx: int(size),
        density_check=True,
        seed_offset=SEED_OFFSET,
        smoke_sed=list(SMOKE_PROD_SED),
        before=before,
        after=after,
    )


def gamd_stages(chain: AmberChain) -> list[Stage]:
    """09_GaMD_Equil (cMD statistics + boost equilibration in one run) and 10_GaMD_Prod in segments, 2 fs, same topology."""
    config = chain.gamd

    def lengths(ctx: StageContext) -> tuple[int, int]:
        if ctx.smoke:
            return SMOKE_STEPS, SMOKE_STEPS
        # dt and ntave of the input the engine runs: 09/10 are written at build and may be edited by hand afterwards
        prod = ctx.path(f"inputs/{PROD}.in").read_text()
        dt = number(prod, "dt", f"{PROD}.in")
        ntave = int(number(prod, "ntave", f"{PROD}.in"))
        equil_ntave = int(number(ctx.path(f"inputs/{EQUIL}.in").read_text(), "ntave", f"{EQUIL}.in"))
        if equil_ntave != ntave:
            raise MdjobsError(
                f"ntave differs between inputs/{EQUIL}.in ({equil_ntave}) and inputs/{PROD}.in ({ntave}): the GaMD statistics "
                "window must be the same in both"
            )
        return segment_steps(config.prod_ns, chain.md.seg_ns, dt, ntave)

    production = GamdSegments(
        name=PROD,
        total=lambda ctx: lengths(ctx)[0],
        segment_size=1,
        segment=lambda ctx, k, size: _prod_run(chain, k, size).stage(),
        lengths=lengths,
    )
    return [_equil_run(chain).stage(), production]
