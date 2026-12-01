"""The general `plumed:` YAML block: collective variables, biases and what is printed (CLAUDE.md §5). Values follow PLUMED's
units (nm, rad, kJ/mol). Physical parameters of a bias or wall have no default: the job states them."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, field_validator, model_validator

from ...core.config import JobModel, JobPath

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_RESERVED = re.compile(r"(opes|metad|wall\d+|restraint\d+|moving\d+|time)")  # labels the writer uses itself


def parse_range(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d+)-(\d+)\s*", text)
    if not m or not 1 <= int(m.group(1)) <= int(m.group(2)):
        raise ValueError(f"'{text}' must look like 10-20")
    return int(m.group(1)), int(m.group(2))


class AtomSelection(JobModel):
    """Atoms of the .gro, by an index group or by residue number / residue name and atom names."""

    group: str | None = None  # a group of system.ndx
    residue: int | None = None
    residues: str | None = None  # a residue number range, e.g. 10-20
    resname: str | None = None  # every residue with this name
    atoms: list[str] = []  # atom names; empty = all atoms of the residue(s)

    @field_validator("atoms", mode="before")
    @classmethod
    def _one_or_many(cls, v):
        return [v] if isinstance(v, str) else v

    @field_validator("residues")
    @classmethod
    def _range(cls, v: str | None) -> str | None:
        if v is not None:
            parse_range(v)
        return v

    @model_validator(mode="after")
    def _one_way(self) -> "AtomSelection":
        given = [k for k in ("group", "residue", "residues", "resname") if getattr(self, k) is not None]
        if len(given) != 1:
            raise ValueError("an atom selection needs exactly one of group, residue, residues or resname")
        if self.group is not None and self.atoms:
            raise ValueError("atoms (names) cannot be combined with group")
        return self


Selections = Annotated[list[AtomSelection], BeforeValidator(lambda v: [v] if isinstance(v, dict) else v)]


class _Cv(JobModel):
    name: str

    @field_validator("name")
    @classmethod
    def _label(cls, v: str) -> str:
        if not _NAME.fullmatch(v) or _RESERVED.fullmatch(v):
            raise ValueError(
                f"'{v}' is not a usable CV name (letters, digits, _; not opes, metad, wallN, restraintN, movingN, time)"
            )
        return v


class DistanceCv(_Cv):
    """Distance between two atoms, or between the centres of mass of two selections."""

    type: Literal["distance"]
    a: Selections = Field(min_length=1)
    b: Selections = Field(min_length=1)


class CoordinationCv(_Cv):
    type: Literal["coordination"]
    a: Selections = Field(min_length=1)
    b: Selections = Field(min_length=1)
    r0_nm: float = Field(gt=0)
    nn: int | None = None  # None = PLUMED's default
    mm: int | None = None


class TorsionCv(_Cv):
    type: Literal["torsion"]
    atoms: Selections = Field(min_length=4, max_length=4)  # four selections of one atom each


class RmsdCv(_Cv):
    type: Literal["rmsd"]
    reference: JobPath  # PDB in PLUMED's reference format (occupancy and beta = align and displacement weights)
    rmsd_type: Literal["OPTIMAL", "SIMPLE"] = "OPTIMAL"


class GyrationCv(_Cv):
    type: Literal["gyration"]
    atoms: Selections = Field(min_length=1)


class AlphaRmsdCv(_Cv):
    type: Literal["alpharmsd"]
    residues: str
    r0_nm: float = Field(0.08, gt=0)

    @field_validator("residues")
    @classmethod
    def _six(cls, v: str) -> str:
        first, last = parse_range(v)
        if last - first + 1 < 6:
            raise ValueError(f"'{v}': ALPHARMSD needs at least 6 residues")
        return v.strip()


Cv = Annotated[DistanceCv | CoordinationCv | TorsionCv | RmsdCv | GyrationCv | AlphaRmsdCv, Field(discriminator="type")]


class OpesBias(JobModel):
    type: Literal["opes_explore", "opes_metad"]
    args: list[str] = Field(min_length=1)  # names of the biased CVs
    barrier_kj: float = Field(gt=0)
    pace: int = Field(gt=0)
    sigma: list[float] | None = None  # one per CV; None = SIGMA=ADAPTIVE
    sigma_min: list[float] | None = None  # with the adaptive sigma, one per CV
    state_stride: int = Field(5000, gt=0)

    @model_validator(mode="after")
    def _per_cv(self) -> "OpesBias":
        for key in ("sigma", "sigma_min"):
            values = getattr(self, key)
            if values is not None and (len(values) != len(self.args) or any(v <= 0 for v in values)):
                raise ValueError(f"{key} needs one positive value per biased CV ({len(self.args)})")
        if self.sigma is not None and self.sigma_min is not None:
            raise ValueError("sigma_min is only used with the adaptive sigma (leave sigma out)")
        return self


class Wall(JobModel):
    type: Literal["upper", "lower"]
    arg: str
    at: float
    kappa: float = Field(gt=0)
    exp: int | None = None  # None = PLUMED's default


class Restraint(JobModel):
    arg: str
    at: float
    kappa: float = Field(gt=0)


class MetadBias(JobModel):
    """Well-tempered metadynamics; the hills are kept in HILLS."""

    args: list[str] = Field(min_length=1)
    sigma: list[float]  # one per CV
    height_kj: float = Field(gt=0)
    pace: int = Field(gt=0)
    biasfactor: float = Field(gt=1)

    @model_validator(mode="after")
    def _per_cv(self) -> "MetadBias":
        if len(self.sigma) != len(self.args) or any(v <= 0 for v in self.sigma):
            raise ValueError(f"sigma needs one positive value per biased CV ({len(self.args)})")
        return self


class MovingStep(JobModel):
    step: int = Field(ge=0)  # MD step at which the restraint is at `at` with `kappa`
    at: float
    kappa: float = Field(ge=0)


class MovingRestraint(JobModel):
    """A restraint whose centre and strength are interpolated between the points of a schedule (steered MD)."""

    arg: str
    schedule: list[MovingStep] = Field(min_length=2)

    @model_validator(mode="after")
    def _increasing(self) -> "MovingRestraint":
        steps = [p.step for p in self.schedule]
        if any(b <= a for a, b in zip(steps, steps[1:], strict=False)):
            raise ValueError(f"the schedule steps must increase: {steps}")
        return self


class Bias(JobModel):
    opes: OpesBias | None = None
    metad: MetadBias | None = None
    walls: list[Wall] = []
    restraints: list[Restraint] = []
    moving: list[MovingRestraint] = []

    @model_validator(mode="after")
    def _driving(self) -> "Bias":
        if self.opes and self.metad:
            raise ValueError("give opes or metad, not both")
        if not (self.opes or self.metad or self.moving):
            raise ValueError("the bias needs opes, metad or a moving restraint")
        return self

    @property
    def adaptive(self) -> "OpesBias | MetadBias | None":
        return self.opes or self.metad


class PrintSpec(JobModel):
    stride: int = Field(500, gt=0)


class PlumedBlock(JobModel):
    cvs: list[Cv] = Field(min_length=1)
    bias: Bias
    print: PrintSpec = PrintSpec()

    @model_validator(mode="after")
    def _references(self) -> "PlumedBlock":
        names = [cv.name for cv in self.cvs]
        if len(set(names)) != len(names):
            raise ValueError(f"CV names must be different: {names}")
        centres = {f"{cv.name}_{side}" for cv in self.cvs if cv.type == "distance" for side in "ab"}
        if taken := sorted(centres & set(names)):
            raise ValueError(f"CV name(s) {taken} are used for the centres of mass of a distance CV; rename them")
        biased = list(self.bias.adaptive.args) if self.bias.adaptive else []
        used = biased + [x.arg for x in (*self.bias.walls, *self.bias.restraints, *self.bias.moving)]
        unknown = sorted(set(used) - set(names))
        if unknown:
            raise ValueError(f"the bias names unknown CV(s) {unknown}; defined: {names}")
        if len(set(biased)) != len(biased):
            raise ValueError("the biased args name a CV twice")
        return self
