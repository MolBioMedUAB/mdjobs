"""Job file schema and loading (CLAUDE.md §5).

JobBase holds the keys every job has. Each method adds its own top-level keys through `MethodPlugin.config_model`; the registry
composes both into one pydantic model per method (`registry.job_model(name)`), so unknown keys are errors everywhere.

Loading order: read YAML -> `protocol:` alias -> pick the plugin -> pick the machine -> substitute {home} {data} {scratch}
{replica} -> validate (relative paths resolve against the YAML's directory).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, ValidationInfo

from . import machines as mach
from .errors import ConfigError

NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _resolve_path(value: Any, info: ValidationInfo) -> Any:
    """Relative paths resolve against the directory of the job YAML (validation context 'base_dir')."""
    if not isinstance(value, (str, os.PathLike)):
        return value
    p = os.path.expanduser(os.fspath(value))
    base = (info.context or {}).get("base_dir")
    if base and not os.path.isabs(p):
        p = os.path.join(base, p)
    return Path(os.path.normpath(p))


JobPath = Annotated[Path, BeforeValidator(_resolve_path)]
"""Use JobPath for every file/directory field of a method's config so that relative paths resolve uniformly."""


class JobModel(BaseModel):
    """Base of every config model: unknown keys are errors."""

    model_config = ConfigDict(extra="forbid")


class SlurmSpec(JobModel):
    time: str | None = None  # None = machine default
    cpus_per_task: int | None = None
    gpus: int | None = None
    partition: str | None = None
    extra: list[str] = []


class StagingSpec(JobModel):
    results_to: str | None = None  # None = machine default; home | data | absolute path
    archive_to: str | None = None
    need_mb: int | None = None
    auto_resubmit: bool | None = None
    sync_every_s: int | None = None


class JobBase(JobModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal[1] = Field(alias="schema")
    name: Annotated[
        str,
        AfterValidator(
            lambda v: (
                v
                if NAME_RE.match(v)
                else (_ for _ in ()).throw(ValueError("must contain only letters, digits, '_', '-' and '.'"))
            )
        ),
    ]
    method: str
    machine: str | None = None
    replica: int = Field(default=1, ge=0)
    workdir: JobPath
    slurm: SlurmSpec = SlurmSpec()
    staging: StagingSpec = StagingSpec()


@dataclass
class LoadedJob:
    job: Any  # instance of the composed per-method model
    raw: dict[str, Any]  # YAML mapping after the protocol alias and placeholder substitution
    yaml_path: Path
    yaml_text: str
    plugin: Any
    detected: mach.Detected

    @property
    def machine(self) -> mach.Machine:
        return self.detected.machine


def format_validation_error(e: ValidationError, source: str, method: str | None = None) -> str:
    lines = []
    for err in e.errors():
        loc = [str(x) for x in err["loc"]]
        key = ".".join(loc) if loc else "<root>"
        t = err["type"]
        if t == "extra_forbidden":
            msg = f"unknown key '{key}' (typo? `mdjobs methods` and docs list the valid keys)"
        elif t == "missing":
            msg = f"missing required key '{key}'"
        else:
            msg = f"'{key}': {err['msg']}" + (
                f" (got {err['input']!r})" if err.get("input") is not None and len(repr(err["input"])) < 60 else ""
            )
        lines.append("  - " + msg)
    return f"{source}: invalid job" + (f" for method '{method}'" if method else "") + ":\n" + "\n".join(lines)


def read_yaml(path: Path, text: str | None = None) -> tuple[dict[str, Any], str]:
    """The mapping and the text of a job file. With text, that text is parsed and path only names it."""
    if text is None:
        try:
            text = path.read_text()
        except OSError as e:
            raise ConfigError(f"cannot read {path}: {e}") from e
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: not valid YAML: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: a job file must be a YAML mapping")
    return data, text


def apply_protocol_alias(raw: dict[str, Any], source: str) -> dict[str, Any]:
    raw = dict(raw)
    if "protocol" in raw:
        if "method" in raw:
            raise ConfigError(f"{source}: give either 'method:' or its alias 'protocol:', not both")
        raw["method"] = raw.pop("protocol")
    return raw


def load_job(
    yaml_path: str | os.PathLike,
    *,
    machines_file: str | os.PathLike | None = None,
    machine_name: str | None = None,
    text: str | None = None,
) -> LoadedJob:
    """text: use it as the content of the job file, which then need not exist yet (`mdjobs submit --rep`)."""
    from . import registry

    path = Path(yaml_path).resolve()
    raw, text = read_yaml(path, text)
    raw = apply_protocol_alias(raw, str(path))
    method = raw.get("method")
    if not isinstance(method, str):
        raise ConfigError(f"{path}: missing 'method:' (registered methods: {', '.join(registry.names())})")
    plugin = registry.get(method)
    detected = mach.detect_machine(machines_file, machine_name)
    replica = raw.get("replica", 1)
    values = mach.placeholder_values(detected.name, detected.machine, replica if isinstance(replica, int) else None)
    raw = mach.substitute_placeholders(raw, values, detected.name)
    model = registry.job_model(method)
    try:
        job = model.model_validate(raw, context={"base_dir": str(path.parent)})
    except ValidationError as e:
        raise ConfigError(format_validation_error(e, str(path), method)) from e
    return LoadedJob(job=job, raw=raw, yaml_path=path, yaml_text=text, plugin=plugin, detected=detected)
