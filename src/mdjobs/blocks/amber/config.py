"""YAML blocks shared by the Amber methods (`system`, `md`, `sanity`, `gate`, `gamd`). Defaults are the legacy defaults of
gamd_pipeline/run_MD.sh (LEGACY_SPEC A, B); several are agent-chosen and not confirmed (CLAUDE.md rule 2): keep them."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, field_validator

from ...core.config import JobModel, JobPath

RANGE = re.compile(r"\d+-\d+")


class AmberSystem(JobModel):
    type: Literal["solution", "membrane"]
    prmtop: JobPath
    inpcrd: JobPath
    protein_residues: str  # backbone / CA restraint masks
    het_residues: str  # restrained with the protein (Fe site, Ca2+), or "none"
    nsolute: int | Literal["auto"] = "auto"  # last solute residue; auto = first water / monovalent ion - 1

    @field_validator("protein_residues")
    @classmethod
    def _protein(cls, v: str) -> str:
        if not RANGE.fullmatch(v):
            raise ValueError("must look like 1-672")
        return v

    @field_validator("het_residues")
    @classmethod
    def _het(cls, v: str) -> str:
        if v.lower() != "none" and not RANGE.fullmatch(v):
            raise ValueError('must look like 673-677, or "none"')
        return v


class MDConfig(JobModel):
    temp_k: float = Field(310.0, gt=0)
    cut_a: float = Field(10.0, gt=0)
    barostat: Literal["berendsen", "mc"] = "berendsen"
    traj_ps: float = Field(100, gt=0)
    prod_ns: int = Field(250, gt=0, strict=True)  # 07 stage, 2 fs; whole ns (user decision)
    seg_ns: int = Field(25, gt=0, strict=True)  # segment length of 07 and of GaMD production
    dens_chunks: int = Field(5, gt=0)
    chunked_stages: list[str] = ["Density"]  # name suffixes of setup stages run as dens_chunks chunks
    cpu_stages: list[str] = []  # name prefixes forced onto the CPU engine
    max_box_restarts: int = Field(5, ge=0)
    save_coords: bool = True
    pdb_mask: str | None = None


class SanityConfig(JobModel):
    enabled: bool = True
    watch_s: float = Field(120, gt=0)
    density_min: float = 0.90
    density_max: float = 1.20


class GateConfig(JobModel):
    enabled: bool = True
    window_ns: float = Field(75, gt=0)
    blocks: int = Field(6, ge=3)
    extend_ns: int = Field(0, ge=0)


class GamdConfig(JobModel):
    mode: Literal["dual", "tot", "dih", "nb", "dualnb"] = "dual"
    prod_ns: float = Field(500, gt=0)
    sigma0p: float = 6.0
    sigma0d: float = 6.0
    ie: Literal[1, 2] = 1
    cmd_aves: int = Field(10, gt=0)
    eb_aves: int = Field(10, gt=0)
    prep_aves: int = Field(2, gt=0)
    ensemble: Literal["nvt", "npt"] = "nvt"
    start: JobPath | None = None  # restart file; None = end of the last 07 segment
