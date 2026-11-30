"""cmd: the amber_standard chain (01..06 setup, 07 unrestrained NPT in segments, stabilization gate). LEGACY_SPEC A, with GAMD=0."""

from __future__ import annotations

from mdjobs.blocks.amber.equilibration import equilibration_chain
from mdjobs.blocks.amber.job import chain
from mdjobs.core.plugin import Stage


def build_stages(job) -> list[Stage]:
    return equilibration_chain(chain(job))
