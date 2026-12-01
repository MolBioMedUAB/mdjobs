"""The `cmd` method: the shared Amber blocks (system, md, sanity, gate) and the `long:` block (08_Long, 4 fs with HMR)."""

from __future__ import annotations

from pydantic import Field

from mdjobs.blocks.amber.job import AmberJobConfig
from mdjobs.core.config import JobModel, JobPath


class LongConfig(JobModel):
    enabled: bool = True
    prmtop_hmr: JobPath | None = None  # hydrogen-mass-repartitioned copy of system.prmtop (required when enabled)
    ns: int = Field(500, gt=0, strict=True)  # whole ns, segments of md.seg_ns


class CmdConfig(AmberJobConfig):
    long: LongConfig = LongConfig()
