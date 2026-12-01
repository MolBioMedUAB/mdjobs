"""Amber engine adapter: pmemd (CPU) / pmemd.cuda with the argument order of run_MD.sh, cpptraj for saved coordinates,
and the parser of per-step energies in .out files.

The CPU engine is plain `pmemd`; pmemd.MPI is never selected automatically (DEVIATIONS 17). Explicit commands from machines.yaml
(`pmemd_cpu`, `pmemd_gpu`, `cpptraj.path`) are split with shlex after expanding $VARS; {python} and {repo} are test tokens."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any

from ..core.errors import MdjobsError
from ..core.machines import expand
from ..core.plugin import Issue, error
from ..core.proc import EngineCall
from .base import EngineAdapter

_NSTEP = re.compile(r"NSTEP\s*=\s*(\d+)\s+TIME\(PS\)\s*=\s*([-\d.]+)\s+TEMP\(K\)\s*=\s*([-\d.]+)")
_VALUES = [re.compile(p + r"\s*=\s*([-\d.]+)") for p in ("EPtot", "VOLUME", "Density")]


def read_out(path: str | Path) -> list[list[float]]:
    """[[t_ps, temp, eptot, volume, density], ...] of a pmemd .out, up to the A V E R A G E S block."""
    rows: list[list[float]] = []
    current = None
    with open(path, errors="replace") as fh:
        for line in fh:
            if "A V E R A G E S" in line:
                break
            m = _NSTEP.search(line)
            if m:
                if current and len(current) == 5:
                    rows.append(current)
                current = [float(m.group(2)), float(m.group(3))]
                continue
            if current is None:
                continue
            for rx in _VALUES:
                found = rx.search(line)
                if found:
                    current.append(float(found.group(1)))
            if len(current) > 5:
                current = current[:5]
    if current and len(current) == 5:
        rows.append(current)
    return rows


def _split(command: str) -> list[str]:
    from ..core.machines import REPO_ROOT

    command = command.replace("{python}", shlex.quote(sys.executable)).replace("{repo}", shlex.quote(str(REPO_ROOT)))
    return shlex.split(os.path.expandvars(command))


class AmberAdapter(EngineAdapter):
    name = "amber"
    capability = "amber"

    def available(self) -> list[Issue]:
        e = self.machine.engines.amber
        if e is None:
            return [error("engine-missing", "machine has no engines.amber entry", "engines.amber")]
        if not (e.amber_home or e.modules or (e.pmemd_cpu and e.pmemd_gpu)):
            return [
                error(
                    "engine-incomplete",
                    "engines.amber gives no way to find pmemd",
                    "engines.amber",
                    "set engines.amber.amber_home, engines.amber.modules, or both pmemd_cpu and pmemd_gpu",
                )
            ]
        return []

    def _home(self) -> str | None:
        """engines.amber.amber_home with $VARS expanded, else the AMBERHOME a module has set."""
        e = self.machine.engines.amber
        return expand(e.amber_home) if e and e.amber_home else os.environ.get("AMBERHOME")

    def env(self) -> dict[str, str]:
        e = self.machine.engines.amber
        return {"AMBERHOME": expand(e.amber_home)} if e and e.amber_home else {}

    def command(self, device: str) -> list[str]:
        e = self.machine.engines.amber
        explicit = e.pmemd_cpu if device == "cpu" else e.pmemd_gpu
        if explicit:
            return _split(explicit)
        binary = "pmemd" if device == "cpu" else "pmemd.cuda"
        home = self._home()
        return [os.path.join(home, "bin", binary)] if home else [binary]

    def cpptraj_command(self) -> list[str] | None:
        """machines.yaml, else cpptraj on PATH, else $AMBERHOME/bin/cpptraj (the legacy order). None when it cannot be
        found: saved coordinates are then written without a pdb (legacy behaviour)."""
        configured = self.machine.engines.cpptraj
        if configured:
            argv = [configured.path] if Path(configured.path).is_file() else _split(configured.path)
        else:
            home = self._home()
            found = shutil.which("cpptraj")
            argv = [found] if found else [os.path.join(home, "bin", "cpptraj")] if home else []
        return argv if argv and shutil.which(argv[0]) else None

    def preflight(self, ctx) -> None:
        for device in ("cpu", "gpu"):
            argv = self.command(device)
            if not shutil.which(argv[0]):
                raise MdjobsError(
                    f"Amber {device.upper()} engine '{argv[0]}' not found on this node: check engines.amber in machines.yaml "
                    "(amber_home, modules, pmemd_cpu/pmemd_gpu)"
                )

    def call(self, op: str, params: dict[str, Any], ctx) -> EngineCall:
        """op 'pmemd': label, device (cpu|gpu), i, o, p, c, r, inf, and optionally ref, x. Output goes to <label>.log.
        op 'cpptraj': label, input (a cpptraj script), log, and optionally parm (the -p topology)."""
        label = str(params["label"])
        if op == "pmemd":
            argv = self.command(params["device"]) + ["-O"]
            for flag in ("i", "o", "p", "c", "r", "ref", "x", "inf"):
                if params.get(flag):
                    argv += [f"-{flag}", str(params[flag])]
            return EngineCall(argv=argv, stdout=f"{label}.log", label=label)
        if op == "cpptraj":
            command = self.cpptraj_command()
            if command is None:
                raise MdjobsError("cpptraj not found")
            parm = ["-p", str(params["parm"])] if params.get("parm") else []
            return EngineCall(
                argv=command + parm + ["-i", str(params["input"])], stdout=str(params["log"]), label=label
            )
        raise MdjobsError(f"amber adapter has no operation '{op}'")

    def parse_energies(self, path: str):
        return read_out(path)
