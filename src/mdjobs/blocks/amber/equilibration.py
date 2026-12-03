"""The setup chain 01..06 and the `amber_standard` preparation (setup -> 07 -> gate).

Stage names come from the packaged templates of the system type, in name order. The first setup stage runs on the CPU, names
ending in a chunked suffix run as `dens_chunks` chunks (one in a smoke run), and the seed ordinal counts every run in order."""

from __future__ import annotations

from ...core.plugin import SegmentedStage, Stage, StageContext
from .render import setup_names
from .stage import AmberChain, PmemdRun


def _chunked(chain: AmberChain, name: str) -> bool:
    return any(name.endswith(f"_{suffix}") for suffix in chain.md.chunked_stages)


def _chunks(chain: AmberChain, ctx: StageContext) -> int:
    return 1 if ctx.smoke else chain.md.dens_chunks


def runs_before(chain: AmberChain, ctx: StageContext, index: int) -> int:
    """Number of engine runs of the setup stages before stage `index` (= the seed ordinal offset)."""
    return sum(_chunks(chain, ctx) if _chunked(chain, n) else 1 for n in setup_names(chain.system_type)[:index])


def setup_count(chain: AmberChain, ctx: StageContext) -> int:
    return runs_before(chain, ctx, len(setup_names(chain.system_type)))


def restart_after(chain: AmberChain, ctx: StageContext, index: int) -> str:
    """Restart written by setup stage `index`; the model coordinates for index -1."""
    if index < 0:
        return str(ctx.local(chain.inpcrd))
    name = setup_names(chain.system_type)[index]
    return f"{name}_{_chunks(chain, ctx):03d}.rst7" if _chunked(chain, name) else f"{name}.rst7"


def setup_end(chain: AmberChain, ctx: StageContext) -> str:
    return restart_after(chain, ctx, len(setup_names(chain.system_type)) - 1)


def _setup_stage(chain: AmberChain, index: int, name: str) -> Stage:
    template = f"inputs/{name}.in"
    device = "cpu" if index == 0 else "gpu"

    def run(run_name: str, ordinal, start) -> PmemdRun:
        return PmemdRun(chain, run_name, template, ordinal=ordinal, start=start, device=device, box_retry=True)

    if not _chunked(chain, name):
        return run(
            name, lambda ctx: runs_before(chain, ctx, index) + 1, lambda ctx: restart_after(chain, ctx, index - 1)
        ).stage()

    def segment(ctx: StageContext, k: int, size: float):
        previous = (lambda c: restart_after(chain, c, index - 1)) if k == 1 else (lambda c: f"{name}_{k - 1:03d}.rst7")
        return run(f"{name}_{k:03d}", lambda c: runs_before(chain, c, index) + k, previous).stage()

    return SegmentedStage(name=name, total=lambda ctx: _chunks(chain, ctx), segment_size=1, segment=segment)


def setup_stages(chain: AmberChain) -> list[Stage]:
    return [_setup_stage(chain, i, name) for i, name in enumerate(setup_names(chain.system_type))]


def equilibration_chain(chain: AmberChain) -> list[Stage]:
    """01..06 setup stages, 07 production in segments, and the stabilization gate (CLAUDE.md §3.2 `amber_standard`)."""
    from .gate import gate_stage
    from .segments import prod_stage

    return setup_stages(chain) + [prod_stage(chain), gate_stage(chain, lambda total: prod_stage(chain, total))]
