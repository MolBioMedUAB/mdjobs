"""YAML blocks shared by GROMACS methods (`system`, `md`, `start`, `stages`, `prod`, `engine`, `site_report`). Defaults are
those of opes_pipeline/run_opes_gmx.sh (LEGACY_SPEC D1); several are agent-chosen and unconfirmed (CLAUDE.md rule 2)."""

from __future__ import annotations

import shlex
from typing import Literal

from pydantic import Field, field_validator, model_validator

from ...core.config import JobModel, JobPath


class GromacsSystem(JobModel):
    type: Literal["solution", "membrane"] = "solution"  # membrane: semi-isotropic pressure coupling in the NPT stages
    top: JobPath  # self-contained: no #include of local .itp files
    gro: JobPath
    ndx: JobPath  # must contain the groups System and Solute
    protein_atoms: int | Literal["auto"] = "auto"  # auto = the atoms before the first residue named protein_end_resname
    protein_end_resname: str = "FE1"
    allowed_grompp_warnings: list[Literal["net_charge"]] = ["net_charge"]


class GromacsMd(JobModel):
    temp_k: float = Field(310.0, gt=0)


class StartConfig(JobModel):
    mode: Literal["full", "from_state"] = "full"
    from_dir: JobPath | None = None  # from_state: a finished run (legacy folder or mdjobs job directory)
    prefix: str = "unbiased"  # from_state: <prefix>.gro and <prefix>.cpt
    mdp_from: Literal["source", "package"] = "source"  # from_state: which production mdp to use

    @model_validator(mode="after")
    def _source(self) -> "StartConfig":
        if self.mode == "from_state" and self.from_dir is None:
            raise ValueError("start.mode: from_state needs start.from_dir")
        if self.mode == "full" and self.from_dir is not None:
            raise ValueError("start.from_dir is only used with start.mode: from_state")
        if not self.prefix or "/" in self.prefix or self.prefix.startswith("."):
            raise ValueError("start.prefix must be a plain file prefix such as unbiased or equil")
        if self.prefix == "prod":
            raise ValueError(
                "start.prefix: prod would collide with this job's production files; copy the source files under another name"
            )
        return self


class StagesConfig(JobModel):
    em1_steps: int = Field(3000, ge=0)
    em2_steps: int = Field(10000, ge=0)
    heat_ps: float = Field(100, gt=0)
    dens_ps: float = Field(500, gt=0)
    ca_ps: float = Field(1000, gt=0)
    equil_ns: float = Field(5, gt=0)
    unbiased_ns: float = Field(50, ge=0)  # 0 = skip: production starts from the equilibration


class ProdConfig(JobModel):
    ns: float = Field(200, gt=0)
    save_ps: float = Field(20, gt=0)  # solute-only xtc interval (also for equil and unbiased)
    seed: int | Literal["auto"] = "auto"  # ld-seed; auto = replica*100000 + 1, -1 = random
    maxh: float | Literal["machine"] = "machine"  # wall-time budget of the whole job in hours

    @field_validator("seed")
    @classmethod
    def _seed(cls, v):
        if v != "auto" and v < -1:
            raise ValueError("seed must be -1 (random), a non-negative number or auto")
        return v

    @field_validator("maxh")
    @classmethod
    def _maxh(cls, v):
        if v != "machine" and v <= 0:
            raise ValueError("maxh must be positive or 'machine'")
        return v


class EngineSettings(JobModel):
    plumed_num_threads: int = Field(1, ge=1)  # more than 1 made ALPHARMSD about 160x slower on the legacy system
    gpu_flags: str = "-nb gpu -pme gpu"  # "" for a CPU-only node
    maxwarn: int = Field(0, ge=0)  # grompp warnings tolerated on top of the allowed ones

    @field_validator("gpu_flags")
    @classmethod
    def _flags(cls, v: str) -> str:
        shlex.split(v)  # raises ValueError on unbalanced quotes
        return v


class SiteCentre(JobModel):
    resname: str


class SiteReportConfig(JobModel):
    """Optional hook (replaces fe_report.py): distances from a centre residue to named partner atoms, after each stage."""

    centre: SiteCentre
    partners: list[tuple[str, str]] = Field(min_length=1)  # [residue name, atom name]
