"""submit.sbatch: plain, commented bash built from the machine entry and the job (CLAUDE.md §5, §7).

The layout is submit.sbatch.j2 (Jinja2); the values are collected here. The script is written by `build` like any rendered input: a hand
edit is kept by later builds. Order: SBATCH header, submission record, modules (python, then the engines), library folders,
engine environment, the Python environment, `exec mdjobs run` (so that signals reach the runner)."""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any

from ..errors import ConfigError
from ..machines import Machine

SCRIPT_NAME = "submit.sbatch"
TEMPLATE_NAME = "submit.sbatch.j2"
LOG_DIR = "logs"
USR1_BEFORE_END = "--signal=B:USR1@900"  # legacy run_opes_gmx.slurm: copy the results before the allocation ends


def _dq(value: str) -> str:
    """Double-quoted for bash: $VARIABLES and ${...} still expand inside the job, commands do not."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$(", "\\$(")
    return f'"{escaped}"'


def _base_engines(engines: set[str]) -> list[str]:
    return sorted({"gromacs" if e.startswith("gromacs") else e for e in engines})


def _gres(machine: Machine, gpus: int | None) -> str | None:
    gres = machine.slurm.gres
    if gpus is None:
        return gres
    if gpus == 0:
        return None
    kind = gres.rsplit(":", 1)[0] if gres and ":" in gres else (gres or "gpu")
    return f"{kind}:{gpus}"


def header(job: Any, machine: Machine, workdir: Path) -> list[str]:
    slurm, own = machine.slurm, job.slurm
    lines = [
        f"--job-name={job.name}",
        "--nodes=1",
        "--ntasks=1",
    ]
    cpus = own.cpus_per_task or slurm.cpus_per_task
    if cpus:
        lines.append(f"--cpus-per-task={cpus}")
    gres = _gres(machine, own.gpus)
    if gres:
        lines.append(f"--gres={gres}")
    partition = own.partition or slurm.partition
    if partition:
        lines.append(f"--partition={partition}")
    time = own.time or slurm.time
    if time:
        lines.append(f"--time={time}")
    lines += [f"--chdir={workdir}", f"--output={workdir}/{LOG_DIR}/%x_%j.log"]
    extra = list(slurm.extra) + list(own.extra)
    if machine.paths.scratch and not any(x.startswith("--signal") for x in extra):
        extra.append(USR1_BEFORE_END)
    return [f"#SBATCH {x}" for x in lines + extra]


def staging_notes(job: Any, machine: Machine, workdir: Path) -> list[str]:
    """The comment that says where the job runs and where its results go (core/slurm/staging.py does the copies)."""
    scratch = machine.paths.scratch
    if not scratch:
        return [
            "No staging: this machine has no paths.scratch in machines.yaml, so the job runs in the job directory.",
            "To run in $SCRATCH, set paths.scratch for the machine and build again.",
        ]
    choice = machine.results_to(job.staging.results_to)
    if choice == "home":
        results = str(workdir)
    elif choice == "data":
        folder = machine.data_folder(workdir)
        results = str(folder) if folder else f"{machine.paths.data}/<job directory relative to {machine.paths.home}>"
    else:
        results = choice
    archive = job.staging.archive_to or "same"
    if archive == "none":
        full = "none (staging.archive_to: none)"
    else:
        base = {"same": results, "home": str(workdir), "data": str(machine.data_folder(workdir) or machine.paths.data)}
        full = f"{base.get(archive, archive)}/<job id>/"
    return [
        "Staging: `mdjobs run` (last line) makes these copies inside the job.",
        f"  1. copy the input files and earlier results to {scratch} (or a mdjobs-* folder in it)",
        "  2. run the simulation there",
        f"  3. copy the results back to {results}",
        f"     every {job.staging.sync_every_s or 1800} s, before the time limit and at the end",
        f"  full copy of the job: {full}",
        "To change the destination, set staging.results_to (home | data | a path) in job.yaml and build again.",
    ]


_SAFE_PATH = re.compile(r"[A-Za-z0-9_./+@:,=~-]+")


def _template() -> Any:
    """Jinja2 is imported here only: `build` renders scripts; `run`, on the compute node, never does."""
    try:
        import jinja2
    except ImportError as e:
        raise ConfigError(
            "jinja2 is not installed in the Python environment of mdjobs: `pip install jinja2` there, or reinstall mdjobs "
            "(`pip install -e <repo>`)"
        ) from e

    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(Path(__file__).parent),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        autoescape=False,  # a shell script: values are quoted by the filters below
    )
    env.filters |= {"sh": lambda value: shlex.quote(str(value)), "dq": _dq}
    return env.get_template(TEMPLATE_NAME)


def render(job: Any, plugin: Any, machine: Machine, machine_name: str, workdir: Path) -> str:
    if not _SAFE_PATH.fullmatch(str(workdir)):  # #SBATCH lines cannot be quoted reliably
        raise ConfigError(f"workdir '{workdir}' has spaces or shell characters, which a batch script cannot take")
    engines = [(name, getattr(machine.engines, name, None)) for name in _base_engines(plugin.engines)]
    modules = list(machine.python.modules)
    library_folders: list[list[str]] = []
    env: list[tuple[str, str]] = []  # (name, value as it stands in the script)
    for name, entry in engines:
        modules += list(getattr(entry, "modules", []) or [])
        folders = list(getattr(entry, "ld_library_path_prepend", []) or [])
        if folders:
            library_folders.append(folders)
        if name == "amber" and entry is not None and entry.amber_home:
            env.append(("AMBERHOME", _dq(os.path.expanduser(entry.amber_home))))
        if name == "gromacs" and entry is not None:
            env += [(k, _dq(v)) for k, v in entry.env.items()]
            env.append(("GMX_MAXBACKUP", "-1"))
    python = machine.python
    venv = os.path.join(os.path.expanduser(python.venv), "bin", "activate") if python.venv else None
    conda_env = conda_sh = None
    if not venv and python.conda:
        conda_env = python.conda.env
        conda_sh = os.path.join(os.path.expanduser(python.conda.base), "etc", "profile.d", "conda.sh")
    return _template().render(
        header=header(job, machine, workdir),
        job_name=job.name,
        method=plugin.name,
        machine=machine_name,
        workdir=workdir,
        script=SCRIPT_NAME,
        modules=modules,
        staging=[" ".join(line.split("\n")) for line in staging_notes(job, machine, workdir)],
        library_folders=library_folders,
        env=env,
        venv=venv,
        conda_env=conda_env,
        conda_sh=conda_sh,
    )
