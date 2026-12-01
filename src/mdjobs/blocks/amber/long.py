"""08_Long: conventional production at 4 fs on the hydrogen-mass-repartitioned (HMR) topology, in segments from the last 07
restart (md_pipeline/run_MD.sh; LEGACY_SPEC C). No restraints, GPU, the sanity checks of the production stages."""

from __future__ import annotations

from pathlib import Path

from ...core.errors import ConfigError, MdjobsError
from ...core.identity import sha256_file
from ...core.plugin import SegmentedStage, StageContext
from ...core.state import atomic_write_text
from .equilibration import setup_count
from .gate import finished_segments
from .segments import steps_per_ns
from .stage import AmberChain, PmemdRun

LONG_STAGE = "08_Long"
HMR_RECORD = "08_Long.hmr.sha256"  # the HMR topology the first segment used: later segments must use the same one


def long_started(workdir: Path) -> bool:
    """A finished 08 segment exists: the topology and the 07 end it continues from are fixed from then on."""
    return any(workdir.glob(f"{LONG_STAGE}_[0-9][0-9][0-9].done"))


def hmr_changed(workdir: Path, prmtop_hmr: Path) -> bool:
    record = workdir / HMR_RECORD
    return long_started(workdir) and record.is_file() and record.read_text().strip() != sha256_file(prmtop_hmr)


def _use_hmr(ctx: StageContext, prmtop_hmr: Path) -> None:
    if not prmtop_hmr.is_file():
        raise MdjobsError(f"{LONG_STAGE}: HMR topology {prmtop_hmr} not found (long.prmtop_hmr)")
    if hmr_changed(ctx.workdir, prmtop_hmr):
        raise ConfigError(
            f"{LONG_STAGE} was started with another HMR topology than {prmtop_hmr}: restore it, or use a new workdir"
        )
    if not long_started(ctx.workdir) or not ctx.exists(HMR_RECORD):
        # until a segment has finished, a wrong file can simply be replaced
        atomic_write_text(ctx.path(HMR_RECORD), sha256_file(prmtop_hmr) + "\n")


def _last_prod_restart(ctx: StageContext) -> str:
    done = finished_segments(ctx)
    if not done:
        raise MdjobsError(f"{LONG_STAGE}: no finished 07 segment to start from")
    return f"{done[-1]}.rst7"


def long_stage(chain: AmberChain, prmtop_hmr: Path, total_ns: int) -> SegmentedStage:
    """Segments of md.seg_ns; a smoke run is one segment of 20 steps. Seeds continue the stage counter of the 07 stage."""

    def total(ctx: StageContext) -> float:
        return chain.md.seg_ns if ctx.smoke else total_ns

    def segment(ctx: StageContext, k: int, size: float):
        return PmemdRun(
            chain,
            f"{LONG_STAGE}_{k:03d}",
            f"inputs/{LONG_STAGE}.in",
            ordinal=lambda c: setup_count(chain, c) + len(finished_segments(c)) + k,
            start=_last_prod_restart if k == 1 else (lambda c: f"{LONG_STAGE}_{k - 1:03d}.rst7"),
            nstlim=lambda c: 20 if c.smoke else int(round(size)) * steps_per_ns(c, LONG_STAGE),
            density_check=True,
            prmtop=prmtop_hmr,
            before=lambda c: _use_hmr(c, prmtop_hmr),
        ).stage()

    return SegmentedStage(name=LONG_STAGE, total=total, segment_size=chain.md.seg_ns, segment=segment)
