"""The method plugin contract (CLAUDE.md §3.1) and the types that cross it.

Changes to this file or to core/stages.py need explicit user approval and a separate commit with tests (rule 7).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict

from .errors import ExitCode  # noqa: F401  (re-exported for plugins)
from .stages import (  # noqa: F401  (re-exported: plugins import their stage types from here)
    ALL_STAGE_TYPES,
    ArrayStage,
    CheckpointedStage,
    CheckStage,
    Decision,
    DriverStage,
    EngineStage,
    Extend,
    GenerateStage,
    Marker,
    MultiWalkerStage,
    Pass,
    ProbeStage,
    SegmentedStage,
    Stage,
    StageContext,
    StageResult,
    Status,
    Stop,
)

if TYPE_CHECKING:  # pragma: no cover
    import typer


@dataclass(frozen=True)
class Issue:
    """One finding of `validate`. severity 'error' makes validate fail (exit 2); 'warn' is printed only."""

    severity: Literal["error", "warn"]
    code: str  # short stable slug, e.g. "engine-missing"
    message: str  # what failed
    where: str | None = None  # key path or file
    hint: str | None = None  # where to look / which option overrides

    def __str__(self) -> str:
        s = f"[{self.severity}] {self.code}: {self.message}"
        if self.where:
            s += f" (at {self.where})"
        if self.hint:
            s += f" -- {self.hint}"
        return s


def error(code: str, message: str, where: str | None = None, hint: str | None = None) -> Issue:
    return Issue("error", code, message, where, hint)


def warn(code: str, message: str, where: str | None = None, hint: str | None = None) -> Issue:
    return Issue("warn", code, message, where, hint)


class OutputSpec(BaseModel):
    """Result and restart patterns (globs relative to the job directory). They drive the staging whitelist and `status`.

    restart   everything a resubmission needs to continue (the whitelist); must include every file the done tests read
    results   files the user wants kept; the whitelist is restart + results minus exclude
    exclude   never staged (e.g. big scratch trajectories of probes)
    inputs    copied into the scratch dir at the start (never overwritten from results)
    """

    model_config = ConfigDict(extra="forbid")
    results: list[str] = []
    restart: list[str] = []
    exclude: list[str] = []
    inputs: list[str] = []

    def whitelist(self) -> list[str]:
        return list(dict.fromkeys(self.restart + self.results))


@dataclass
class Progress:
    """What `status` shows for a job."""

    stage: str | None  # first stage that is not done, None when finished
    index: int  # 0-based index of that stage (n_stages when finished)
    n_stages: int
    done: float | None = None  # e.g. ns done
    total: float | None = None  # e.g. ns planned
    unit: str = ""
    verdicts: dict[str, str] = field(default_factory=dict)
    finished: bool = False

    def text(self) -> str:
        if self.finished:
            base = "finished"
        else:
            base = f"{self.stage} ({self.index + 1}/{self.n_stages})"
        if self.done is not None and self.total:
            base += f"  {self.done:g}/{self.total:g} {self.unit}".rstrip()
        return base


class MethodPlugin:
    """Base class of every method. A method package exposes `PLUGIN = <subclass>` in its __init__.py and nothing else.

    name          YAML `method:` value
    engines       engine capability names it needs ({"mock"}, {"amber"}, {"gromacs_plumed"}); checked against the machine
    config_model  pydantic model (extra='forbid') of ALL top-level keys this method adds to the job file (e.g. system, md,
                  sanity, gate, gamd); the registry composes it with JobBase into the job model
    config_key    the primary block key (default: the method name); used in docs and by `dev new-method`
    version       bump when outputs or defaults change; recorded in job.resolved.yaml
    """

    name: ClassVar[str]
    engines: ClassVar[set[str]]
    config_model: ClassVar[type[BaseModel]]
    version: ClassVar[str]
    config_key: ClassVar[str | None] = None

    @property
    def key(self) -> str:
        return self.config_key or self.name

    @property
    def private(self) -> bool:
        return self.name.startswith("_")

    # ---- required
    def stages(self, job: Any) -> list[Stage]:
        """Declarative stage list. Pure function of the job: no file access, no engine."""
        raise NotImplementedError

    def identity(self, job: Any) -> dict:
        """{"fields": {...JSON-able...}, "files": [absolute paths]}. A change of a field or of a file's sha256 refuses a rerun."""
        raise NotImplementedError

    def outputs(self, job: Any) -> OutputSpec:
        raise NotImplementedError

    # ---- optional, with defaults
    def validate(self, job: Any, machine: Any) -> list[Issue]:
        """Method-specific checks. No engine calls (rule 4)."""
        return []

    def build(self, job: Any, workdir: Path) -> None:
        """Render inputs and copy start files into `workdir` (the core hands over a scratch dir and installs the files).
        Must be deterministic: the same job gives byte-identical files (no timestamps)."""

    def external_inputs(self, job) -> list[Path]:
        """Files outside the job directory that the run reads. Staging copies them to scratch; stages must open them
        through ctx.local(path). Files that build() copies into inputs/ do not belong here."""
        return []

    def progress(self, workdir: Path) -> Progress:
        """Default: the first stage whose done test fails. Override to add lengths (ns done / total) and verdicts."""
        from .jobdir import stage_status

        return progress_from_status(stage_status(workdir))

    def cli(self) -> "typer.Typer | None":
        """Optional `mdjobs analyse <name> ...` subcommands."""
        return None


def progress_from_status(status: list[tuple[str, bool]], verdicts: dict[str, str] | None = None) -> Progress:
    n = len(status)
    for i, (name, done) in enumerate(status):
        if not done:
            return Progress(stage=name, index=i, n_stages=n, verdicts=verdicts or {})
    return Progress(stage=None, index=n, n_stages=n, verdicts=verdicts or {}, finished=True)
