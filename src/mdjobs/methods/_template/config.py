"""YAML blocks of the `_template` method. Units are part of the field names where a bare number would be ambiguous.

Marker lines (`# kind-begin: X` ... `# kind-end: X`, or `# kind:X` at the end of a line) are consumed by
`mdjobs dev new-method --kind`; they are comments and harmless in a finished method (delete them there).
"""
from __future__ import annotations

from pydantic import Field, field_validator

from mdjobs.core.config import JobModel, JobPath


class ToySystem(JobModel):
    input: JobPath                                # a text file; its sha256 is part of the identity


class ToyBlock(JobModel):
    seed_label: str = "toy"                       # identity: written into every input
    steps_per_unit: int = Field(100, gt=0)        # identity: engine steps per "unit" (think ns)
    equil_steps: int = Field(200, gt=0)
    # kind-begin: segmented
    prod_units: float = Field(6, gt=0)            # not identity: a longer value extends the run
    seg_units: float = Field(2, gt=0)             # identity: segment length
    # kind-end: segmented
    # kind-begin: check
    gate_enabled: bool = True
    gate_min_units: float = Field(4, gt=0)        # the gate wants at least this much production
    gate_extend_units: float = Field(2, ge=0)     # it may extend production by at most this much
    # kind-end: check
    # kind-begin: checkpointed
    long_units: float = Field(3, gt=0)            # one checkpointed run of this length
    # kind-end: checkpointed
    # kind-begin: probe
    probe_candidates: list[str] = ["A", "B"]      # tried in order; the first that works is stored
    # kind-end: probe

    @field_validator("seed_label")
    @classmethod
    def _label(cls, v: str) -> str:
        if not v.replace("_", "").isalnum():
            raise ValueError("letters, digits and '_' only")
        return v


class ToyConfig(JobModel):
    """All top-level keys this method adds to the job file (the core adds schema, name, method, machine, replica, workdir, slurm, staging)."""

    system: ToySystem
    toy: ToyBlock = ToyBlock()
