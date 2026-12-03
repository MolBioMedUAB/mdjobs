"""machines.yaml: schema, lookup, detection and capabilities (CLAUDE.md §5). No machine facts live in code.

Lookup of the file: --machines FILE, $MDJOBS_MACHINES, <repo>/machines.yaml, ~/.config/mdjobs/machines.yaml.
Machine: --machine NAME, $MDJOBS_MACHINE, then the first entry whose `detect` rules match, else an error.
Nothing here calls an engine (rule 4): `check()` only tests that configured paths exist.
"""

from __future__ import annotations

import os
import re
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from .errors import ConfigError

REPO_ROOT = Path(__file__).resolve().parents[3]
OUTSIDE_HOME = "_outside_home"  # under paths.data: job directories that are not under paths.home


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Detect(_M):
    hostname: list[str] = []
    env_present: list[str] = []
    path_exists: list[str] = []


class Paths(_M):
    home: str
    data: str | None = None
    scratch: str | None = None


class CondaSpec(_M):
    base: str
    env: str


class PythonEnv(_M):
    modules: list[str] = []
    venv: str | None = None
    conda: CondaSpec | None = None


class MachineSlurm(_M):
    partition: str | None = None
    gres: str | None = None
    cpus_per_task: int | None = None
    time: str | None = None
    extra: list[str] = []


class AmberEngine(_M):
    modules: list[str] = []
    amber_home: str | None = None
    pmemd_cpu: str | None = None
    pmemd_gpu: str | None = None


class GromacsEngine(_M):
    modules: list[str] = []
    gmx: str | None = None
    plumed: bool = False
    env: dict[str, str] = {}
    ld_library_path_prepend: list[str] = []
    login_node_runs_engine: bool = True


class CpptrajEngine(_M):
    path: str


class MockEngine(_M):
    """Test machines only: a command (tokens {python} and {repo} are substituted) that implements the mock engine."""

    cmd: str


class Engines(_M):
    amber: AmberEngine | None = None
    gromacs: GromacsEngine | None = None
    cpptraj: CpptrajEngine | None = None
    mock: MockEngine | None = None


class MachineStaging(_M):
    results_to: str | None = None  # None = data if the machine has paths.data, else home


class Analysis(_M):
    nice: int | None = None
    omp_threads: int | None = None
    detach: bool = False


class Machine(_M):
    detect: Detect
    scheduler: Literal["slurm"]
    accounting: bool = True
    slurm: MachineSlurm = MachineSlurm()
    paths: Paths
    python: PythonEnv = PythonEnv()
    engines: Engines = Engines()
    staging: MachineStaging = MachineStaging()
    maxh: float | None = None
    analysis: Analysis = Analysis()

    def results_to(self, job_choice: str | None) -> str:
        """Where a staged job keeps its results: the job's choice, the machine's, then data if there is one, else home."""
        return job_choice or self.staging.results_to or ("data" if self.paths.data else "home")

    def data_folder(self, workdir: Path) -> Path | None:
        """Where results_to: data keeps the results of `workdir`; None if paths.data (or home) is not set here."""
        data = expand(self.paths.data or "")
        if not data or "$" in data:
            return None
        if workdir.is_relative_to(Path(data).resolve()):
            return workdir  # the job directory is already in the data area
        try:
            relative = workdir.relative_to(Path(expand(self.paths.home)).resolve())
        except ValueError:
            # the whole path (replicas are often all called rep1), apart from the folders of jobs under home
            relative = Path(OUTSIDE_HOME, *workdir.parts[1:])
        return Path(data) / relative

    def capabilities(self) -> set[str]:
        caps: set[str] = set()
        e = self.engines
        if e.amber:
            caps.add("amber")
        if e.gromacs:
            caps.add("gromacs")
            if e.gromacs.plumed:
                caps.add("gromacs_plumed")
        if e.cpptraj:
            caps.add("cpptraj")
        if e.mock:
            caps.add("mock")
        return caps


@dataclass
class Detected:
    name: str
    rule: str
    machine: Machine
    file: Path | None = None


# ------------------------------------------------------------------------------------------------ file
def find_machines_file(explicit: str | os.PathLike | None = None) -> Path:
    candidates: list[tuple[str, Path]] = []
    if explicit:
        candidates.append(("--machines", Path(explicit)))
    elif os.environ.get("MDJOBS_MACHINES"):
        candidates.append(("$MDJOBS_MACHINES", Path(os.environ["MDJOBS_MACHINES"])))
    else:
        candidates += [
            ("<repo>/machines.yaml", REPO_ROOT / "machines.yaml"),
            ("~/.config/mdjobs/machines.yaml", Path.home() / ".config" / "mdjobs" / "machines.yaml"),
        ]
    for _label, p in candidates:
        if p.is_file():
            return p
    tried = ", ".join(f"{label} ({p})" for label, p in candidates)
    raise ConfigError(
        f"no machines.yaml found; looked at: {tried}. Copy examples/machines.example.yaml to <repo>/machines.yaml "
        "or pass --machines FILE."
    )


def load_raw(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: not valid YAML: {e}") from e
    if not isinstance(data, dict) or not data:
        raise ConfigError(f"{path}: expected a mapping of machine name -> entry")
    return data


def parse_machine(name: str, raw: Any, source: Path | str = "machines.yaml") -> Machine:
    """Validate one entry. Errors say which key of which machine is wrong."""
    try:
        return Machine.model_validate(raw)
    except ValidationError as e:
        lines = []
        for err in e.errors():
            loc = ".".join(str(x) for x in err["loc"])
            if err["type"] == "missing":
                lines.append(f"missing key '{loc}'")
            elif err["type"] == "extra_forbidden":
                lines.append(f"unknown key '{loc}'")
            else:
                lines.append(f"'{loc}': {err['msg']}")
        raise ConfigError(f"{source}: machine '{name}': " + "; ".join(lines)) from e


def _rule_matches(det: Detect, names: list[str]) -> str | None:
    """Return a description of the match or None. hostname AND env_present AND path_exists; at least one condition."""
    if not (det.hostname or det.env_present or det.path_exists):
        return None
    parts = []
    if det.hostname:
        hit = next(((rx, n) for rx in det.hostname for n in names if re.search(rx, n)), None)
        if not hit:
            return None
        parts.append(f"hostname /{hit[0]}/ matched '{hit[1]}'")
    for v in det.env_present:
        if v not in os.environ:
            return None
        parts.append(f"${v} is set")
    for p in det.path_exists:
        if not Path(os.path.expandvars(p)).exists():
            return None
        parts.append(f"{p} exists")
    return ", ".join(parts)


def detect_machine(machines_file: str | os.PathLike | None = None, machine_name: str | None = None) -> Detected:
    path = find_machines_file(machines_file)
    raw = load_raw(path)
    if machine_name:
        rule = "--machine"
    elif os.environ.get("MDJOBS_MACHINE"):
        machine_name, rule = os.environ["MDJOBS_MACHINE"], "$MDJOBS_MACHINE"
    else:
        names = list(dict.fromkeys([socket.getfqdn(), socket.gethostname()]))
        for name, entry in raw.items():
            try:
                det = Detect.model_validate((entry or {}).get("detect", {}))
            except ValidationError as e:
                raise ConfigError(f"{path}: machine '{name}': bad 'detect' block: {e.errors()[0]['msg']}") from e
            why = _rule_matches(det, names)
            if why:
                machine_name, rule = name, f"detect rule of '{name}': {why}"
                break
        else:
            raise ConfigError(
                f"no machine in {path} matches this host (hostnames seen: {', '.join(names)}). "
                f"Configured machines: {', '.join(raw)}. Use --machine NAME or $MDJOBS_MACHINE, or add a detect rule."
            )
    if machine_name not in raw:
        raise ConfigError(f"machine '{machine_name}' is not in {path} (configured: {', '.join(raw)})")
    return Detected(machine_name, rule, parse_machine(machine_name, raw[machine_name], path), path)


# ------------------------------------------------------------------------------------------------ paths and placeholders
def expand(p: str) -> str:
    """Expand $VARS and ~. Variables that are not set stay as written (they may exist inside the job)."""
    return os.path.expanduser(os.path.expandvars(p))


def placeholder_values(machine_name: str, machine: Machine, replica: int | None) -> dict[str, str | None]:
    return {
        "home": expand(machine.paths.home),
        "data": expand(machine.paths.data) if machine.paths.data else None,
        "scratch": expand(machine.paths.scratch) if machine.paths.scratch else None,
        "replica": None if replica is None else str(replica),
    }


_PLACEHOLDER = re.compile(r"\{(home|data|scratch|replica)\}")
_UNSET_VAR = re.compile(r"\$\{?([A-Za-z_]\w*)\}?")  # left over after expandvars: the variable is not set


def substitute_placeholders(obj: Any, values: dict[str, str | None], machine_name: str, _where: str = "") -> Any:
    """Replace {home} {data} {scratch} {replica} in every string value. Other braces are left alone."""
    if isinstance(obj, str):

        def rep(m: re.Match) -> str:
            v = values[m.group(1)]
            if v is None:
                what = "paths." + m.group(1) if m.group(1) != "replica" else "replica"
                raise ConfigError(
                    f"'{{{m.group(1)}}}' used at '{_where or '<root>'}' but machine '{machine_name}' has no {what} "
                    f"(set it in machines.yaml, or use another path)"
                )
            unset = _UNSET_VAR.search(v) if m.group(1) != "replica" else None
            if unset:
                raise ConfigError(
                    f"'{{{m.group(1)}}}' used at '{_where or '<root>'}' resolves to '{v}' on this host: environment variable "
                    f"{unset.group(1)} is not set (machine '{machine_name}', paths.{m.group(1)}). Set the variable, or give "
                    f"paths.{m.group(1)} a literal path in machines.yaml."
                )
            return v

        return _PLACEHOLDER.sub(rep, obj)
    if isinstance(obj, dict):
        return {
            k: substitute_placeholders(v, values, machine_name, f"{_where}.{k}" if _where else str(k))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [substitute_placeholders(v, values, machine_name, f"{_where}[{i}]") for i, v in enumerate(obj)]
    return obj


# ------------------------------------------------------------------------------------------------ check (no engine calls)
def check_machine(name: str, m: Machine) -> list[tuple[str, str, str]]:
    """[(status, key, detail)] with status ok | MISSING | unverified. Only existence of paths; no engine is started."""
    out: list[tuple[str, str, str]] = []

    def path(key: str, p: str | None, required: bool = True) -> None:
        if not p:
            return
        e = expand(p)
        if "$" in e:
            out.append(("unverified", key, f"{p} (environment variable not set here: cannot verify)"))
        elif Path(e).exists():
            out.append(("ok", key, e))
        else:
            out.append(("MISSING" if required else "unverified", key, f"{e} does not exist on this host"))

    path("paths.home", m.paths.home)
    path("paths.data", m.paths.data)
    path("paths.scratch", m.paths.scratch)
    path("python.venv", m.python.venv)
    if m.python.conda:
        path("python.conda.base", m.python.conda.base)
    if m.engines.amber:
        path("engines.amber.amber_home", m.engines.amber.amber_home)
    if m.engines.gromacs:
        path("engines.gromacs.gmx", m.engines.gromacs.gmx)
        for i, d in enumerate(m.engines.gromacs.ld_library_path_prepend):
            path(f"engines.gromacs.ld_library_path_prepend[{i}]", d, required=False)
    if m.engines.cpptraj:
        path("engines.cpptraj.path", m.engines.cpptraj.path)
    for key, mods in (
        ("python.modules", m.python.modules),
        ("engines.amber.modules", m.engines.amber.modules if m.engines.amber else []),
        ("engines.gromacs.modules", m.engines.gromacs.modules if m.engines.gromacs else []),
    ):
        if mods:
            out.append(("unverified", key, f"modules {', '.join(mods)} are loaded inside the job; not checked here"))
    return out
