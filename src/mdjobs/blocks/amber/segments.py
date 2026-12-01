"""The unrestrained 07 stage in segments 07_Prod_NNN of seg_ns, each from the previous restart, on the GPU, no box retry.
Segment k has seed ordinal (setup runs) + k, so a gate extension or a longer prod_ns reproduces the same numbers."""

from __future__ import annotations

from ...core.plugin import SegmentedStage, StageContext
from .equilibration import setup_count, setup_end
from .namelist import number
from .render import PROD_STAGE
from .stage import AmberChain, PmemdRun


def steps_per_ns(ctx: StageContext, stage: str = PROD_STAGE) -> int:
    """From the dt of the rendered (possibly hand-edited) input of that stage."""
    return int(1000 / number(ctx.path(f"inputs/{stage}.in").read_text(), "dt", f"{stage}.in") + 1e-6)


def prod_stage(chain: AmberChain, total_ns: int | None = None) -> SegmentedStage:
    """`total_ns` overrides md.prod_ns (gate extension). A smoke run is one segment of 20 steps."""
    md = chain.md

    def total(ctx: StageContext) -> float:
        return md.seg_ns if ctx.smoke else (total_ns or md.prod_ns)

    def segment(ctx: StageContext, k: int, size: float):
        return PmemdRun(
            chain,
            f"{PROD_STAGE}_{k:03d}",
            f"inputs/{PROD_STAGE}.in",
            ordinal=lambda c: setup_count(chain, c) + k,
            start=(lambda c: setup_end(chain, c)) if k == 1 else (lambda c: f"{PROD_STAGE}_{k - 1:03d}.rst7"),
            nstlim=lambda c: 20 if c.smoke else int(round(size)) * steps_per_ns(c),
            density_check=True,
        ).stage()

    return SegmentedStage(name=PROD_STAGE, total=total, segment_size=md.seg_ns, segment=segment)
