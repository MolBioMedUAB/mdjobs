"""The `opes` method: the shared GROMACS blocks plus the `opes:` block (OPES-explore on helicity, ALPHARMSD). Defaults are
those of opes_pipeline/ (LEGACY_SPEC D1); the CV residues are ALOX5 helix alpha2. See METHOD.md."""

from __future__ import annotations

import re

from pydantic import Field, field_validator, model_validator

from mdjobs.blocks.gromacs.config import (
    EngineSettings,
    GromacsMd,
    GromacsSystem,
    ProdConfig,
    SiteReportConfig,
    StagesConfig,
    StartConfig,
)
from mdjobs.blocks.plumed.config import PlumedBlock
from mdjobs.core.config import JobModel

_RANGE = re.compile(r"(\d+)-(\d+)")


def parse_range(text: str) -> tuple[int, int]:
    m = _RANGE.fullmatch(text.strip())
    if not m:
        raise ValueError(f"'{text}' must look like 172-198")
    first, last = int(m.group(1)), int(m.group(2))
    if first < 1 or last < first:
        raise ValueError(f"'{text}': the first residue must be at least 1 and not above the last")
    return first, last


def _helix_range(text: str) -> str:
    first, last = parse_range(text)
    if last - first + 1 < 6:
        raise ValueError(f"'{text}': ALPHARMSD needs at least 6 residues")
    return text.strip()


class CvRange(JobModel):
    residues: str

    @field_validator("residues")
    @classmethod
    def _range(cls, v: str) -> str:
        return _helix_range(v)


class OpesBlock(JobModel):
    cv1: CvRange = CvRange(residues="172-198")
    cv2: CvRange | None = None  # a second biased helicity CV = 2D OPES
    barrier_kj: float = Field(100.0, gt=0)  # the legacy setup script; the legacy driver's own default was 50
    pace: int = Field(500, gt=0)
    sigma_min: float = Field(0.1, gt=0)
    r0_nm: float = Field(0.08, gt=0)
    colvar_stride: int = Field(500, gt=0)
    state_stride: int = Field(5000, gt=0)
    ee_residues: str = "172-198"  # end-to-end distance and radius of gyration (printed only)
    monitor_ranges: list[str] = []  # printed only, never biased
    monitor_windows: str | None = None  # every six-residue window of this range (printed only)

    @field_validator("ee_residues")
    @classmethod
    def _ee(cls, v: str) -> str:
        parse_range(v)
        return v.strip()

    @field_validator("monitor_ranges")
    @classmethod
    def _monitors(cls, v: list[str]) -> list[str]:
        return [_helix_range(x) for x in v]

    @field_validator("monitor_windows")
    @classmethod
    def _windows(cls, v: str | None) -> str | None:
        return None if v is None else _helix_range(v)


class OpesMethodConfig(JobModel):
    system: GromacsSystem
    md: GromacsMd = GromacsMd()
    start: StartConfig = StartConfig()
    stages: StagesConfig = StagesConfig()
    prod: ProdConfig = ProdConfig()
    opes: OpesBlock | None = None  # the helix preset; the default when no `plumed:` block is given
    plumed: PlumedBlock | None = None  # any other CVs and biases
    engine: EngineSettings = EngineSettings()
    site_report: SiteReportConfig | None = None

    @model_validator(mode="after")
    def _one_definition(self) -> "OpesMethodConfig":
        if self.opes is not None and self.plumed is not None:
            raise ValueError("give either `opes:` (the helix preset) or `plumed:`, not both")
        if self.opes is None and self.plumed is None:
            self.opes = OpesBlock()
        return self
