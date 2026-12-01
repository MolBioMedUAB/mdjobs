"""cmd: the amber_standard chain (01..06 setup, 07 unrestrained NPT in segments, stabilization gate), then 08_Long at 4 fs with
the HMR topology (LEGACY_SPEC A with GAMD=0, and C)."""

from __future__ import annotations

from mdjobs.blocks.amber.equilibration import equilibration_chain
from mdjobs.blocks.amber.job import chain
from mdjobs.blocks.amber.long import long_stage
from mdjobs.core.plugin import Stage


def build_stages(job) -> list[Stage]:
    amber = chain(job)
    stages = equilibration_chain(amber)
    if job.long.enabled and job.long.prmtop_hmr is not None:
        stages.append(long_stage(amber, job.long.prmtop_hmr, job.long.ns))
    return stages
