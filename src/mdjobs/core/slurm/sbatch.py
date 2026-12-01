"""submit.sbatch: plain, commented bash built from the machine entry and the job (CLAUDE.md §5, §7).

Plain Python instead of Jinja2 (not installed; DEVIATIONS). The script is written by `build` like any rendered input: a hand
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


_SAFE_PATH = re.compile(r"[A-Za-z0-9_./+@:,=~-]+")


def render(job: Any, plugin: Any, machine: Machine, machine_name: str, workdir: Path) -> str:
    if not _SAFE_PATH.fullmatch(str(workdir)):  # #SBATCH lines cannot be quoted reliably
        raise ConfigError(f"workdir '{workdir}' has spaces or shell characters, which a batch script cannot take")
    engines = [(name, getattr(machine.engines, name, None)) for name in _base_engines(plugin.engines)]
    out = ["#!/bin/bash -l"]
    out += header(job, machine, workdir)
    out += [
        "",
        f"# Job {job.name} (method {plugin.name}, machine {machine_name}). Written by `mdjobs build`; a hand edit is kept.",
        f"# Submit with `mdjobs submit {shlex.quote(str(workdir))}` (or `sbatch {SCRIPT_NAME}` from the job directory).",
        "set -o pipefail",
        "",
        'echo "================ submission record ================"',
        "echo \"date: $(date '+%F %T')   host: $(hostname)   job: ${SLURM_JOB_ID:-none}\"",
        f'echo "command: mdjobs run "{shlex.quote(str(workdir))} "$*"',
        'echo "===================================================="',
    ]
    modules = list(machine.python.modules)
    for _, entry in engines:
        modules += list(getattr(entry, "modules", []) or [])
    if modules:
        out += ["", "# modules: python first, then the engine"]
        out += ["if type module >/dev/null 2>&1; then"]
        out += [f"  module load {shlex.quote(m)}" for m in modules]
        out += ["  module list 2>&1", "fi"]
    for _, entry in engines:
        folders = list(getattr(entry, "ld_library_path_prepend", []) or [])
        if folders:
            out += ["", "# libraries the engine build needs (only folders that exist)"]
            out += [f"for d in {' '.join(_dq(f) for f in folders)}; do"]
            out += ['  if [ -d "$d" ]; then export LD_LIBRARY_PATH="$d${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"; fi']
            out += ["done"]
    env: list[str] = []
    for name, entry in engines:
        if name == "amber" and entry is not None and entry.amber_home:
            env.append(f"export AMBERHOME={_dq(os.path.expanduser(entry.amber_home))}")
        if name == "gromacs" and entry is not None:
            env += [f"export {k}={_dq(v)}" for k, v in entry.env.items()]
            env.append("export GMX_MAXBACKUP=-1")
    if env:
        out += [""] + env
    python = machine.python
    if python.venv:
        out += ["", "# the Python environment that holds mdjobs"]
        out += [f"source {_dq(os.path.join(os.path.expanduser(python.venv), 'bin', 'activate'))}"]
    elif python.conda:
        base = os.path.expanduser(python.conda.base)
        out += ["", "# the conda environment that holds mdjobs"]
        out += [f"source {_dq(os.path.join(base, 'etc', 'profile.d', 'conda.sh'))}"]
        out += [f"conda activate {shlex.quote(python.conda.env)}"]
    out += [
        "",
        "# exit code 4 (wall-time budget reached, resubmit to continue) is reported to SLURM as success",
        "export MDJOBS_WRAPPER=1",
        f'exec mdjobs run {shlex.quote(str(workdir))} "$@"',
        "",
    ]
    return "\n".join(out)
