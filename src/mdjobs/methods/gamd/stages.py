"""gamd: the amber_standard chain, then 09_GaMD_Equil (cMD statistics + boost equilibration) and 10_GaMD_Prod in segments."""

from __future__ import annotations

from mdjobs.blocks.amber.boost import gamd_stages
from mdjobs.blocks.amber.equilibration import equilibration_chain
from mdjobs.blocks.amber.job import chain
from mdjobs.core.plugin import Stage


def build_stages(job) -> list[Stage]:
    c = chain(job, job.gamd)
    return equilibration_chain(c) + gamd_stages(c)
