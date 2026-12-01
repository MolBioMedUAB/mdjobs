"""GROMACS engine adapter: gmx / gmx_mpi with the argument order of run_opes_gmx.sh, its start-up check (with the GLIBCXX
retry), and the detection of a -maxh stop in the engine's own .log. PLUMED belongs to this adapter.

gmx is `engines.gromacs.gmx` (a path, or a command line such as "srun -n 1 gmx_mpi"), else gmx or gmx_mpi on PATH after
the module load. Threads: SLURM_CPUS_PER_TASK, else OMP_NUM_THREADS, else 8 (LEGACY_SPEC D1)."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..core import log
from ..core.errors import MdjobsError
from ..core.machines import REPO_ROOT, expand
from ..core.plugin import Issue, error
from ..core.proc import EngineCall
from .base import EngineAdapter

VERSION_FILE = "gmx_version.txt"
WALLTIME_TEXT = "Run time exceeded"
_PLUMED = re.compile(r"plumed support:.*enabled", re.I)  # legacy: *lumed support:*enabled*
_VERSION_LINES = re.compile(r"GROMACS version|Precision|MPI library|GPU support|PLUMED", re.I)
LIBSEARCH = "/prod /opt /apps /usr/local /software"
GLIBCXX_NEEDED = b"GLIBCXX_3.4.32"


def _number(value: float) -> str:
    return str(int(value)) if float(value) == int(value) else repr(float(value))


def find_libstdcxx(roots: list[str], max_depth: int = 6) -> Iterator[str]:
    """libstdc++.so.6 files under `roots` that provide the needed GLIBCXX version (legacy preflight)."""
    for root in roots:
        base = Path(root)
        if not base.is_dir():
            continue
        for current, dirs, files in os.walk(base):
            if len(Path(current).relative_to(base).parts) >= max_depth - 1:
                dirs[:] = []
            if "libstdc++.so.6" in files:
                path = os.path.join(current, "libstdc++.so.6")
                try:
                    if GLIBCXX_NEEDED in Path(path).read_bytes():
                        yield path
                except OSError:
                    continue


class GromacsAdapter(EngineAdapter):
    name = "gromacs"
    capability = "gromacs"

    def __init__(self, machine: Any):
        super().__init__(machine)
        self.plumed_enabled = False
        self._library_dirs: list[str] = []  # added by the GLIBCXX retry
        self._walltime_before: dict[str, int] = {}

    # ------------------------------------------------------------------------------------------ machine
    def available(self) -> list[Issue]:
        if self.machine.engines.gromacs is None:
            return [error("engine-missing", "machine has no engines.gromacs entry", "engines.gromacs")]
        return []

    def command(self) -> list[str]:
        entry = self.machine.engines.gromacs
        if entry and entry.gmx:
            text = entry.gmx.replace("{python}", shlex.quote(sys.executable)).replace(
                "{repo}", shlex.quote(str(REPO_ROOT))
            )
            text = os.path.expandvars(text)
            return [text] if Path(text).is_file() else shlex.split(text)
        found = shutil.which("gmx") or shutil.which("gmx_mpi")
        return [found or "gmx"]

    def is_mpi(self) -> bool:
        return "mpi" in os.path.basename(self.command()[-1])

    def parallel_flags(self) -> list[str]:
        threads = os.environ.get("SLURM_CPUS_PER_TASK") or os.environ.get("OMP_NUM_THREADS") or "8"
        return ["-ntomp", threads] if self.is_mpi() else ["-ntmpi", "1", "-ntomp", threads]

    def env(self) -> dict[str, str]:
        env = {"GMX_MAXBACKUP": "-1"}
        entry = self.machine.engines.gromacs
        if entry is None:
            return env
        for key, value in entry.env.items():
            env[key] = expand(value)
        prepend = self._library_dirs + [d for d in map(expand, entry.ld_library_path_prepend) if os.path.isdir(d)]
        if prepend:
            old = os.environ.get("LD_LIBRARY_PATH")
            env["LD_LIBRARY_PATH"] = ":".join(prepend + ([old] if old else []))
        return env

    # ------------------------------------------------------------------------------------------ preflight
    def _version(self, ctx) -> tuple[bool, str]:
        ctx.path(VERSION_FILE).unlink(missing_ok=True)
        result = ctx.run(self.call("version", {}, ctx))
        return result.ok, result.new_output()

    def preflight(self, ctx) -> None:
        argv = self.command()
        if not shutil.which(argv[0]):
            raise MdjobsError(
                f"GROMACS '{argv[0]}' not found on this node: check engines.gromacs (modules, gmx) in machines.yaml"
            )
        ok, out = self._version(ctx)
        if not ok and ("GLIBCXX" in out or "CXXABI" in out):
            log.info("the C++ runtime is too old for this GROMACS build; looking for a newer libstdc++.so.6 ...")
            for library in find_libstdcxx(os.environ.get("LIBSEARCH", LIBSEARCH).split()):
                self._library_dirs = [os.path.dirname(library)]
                log.info(f"trying LD_LIBRARY_PATH += {self._library_dirs[0]}")
                ok, out = self._version(ctx)
                if ok:
                    log.info(
                        "OK. To make this permanent add the matching compiler module or the folder to "
                        "engines.gromacs.modules / ld_library_path_prepend in machines.yaml"
                    )
                    break
            else:
                self._library_dirs = []
        if not ok:
            raise MdjobsError(
                f"{shlex.join(argv)} does not start:\n{out[-2000:]}\nLoad the modules it was built with: "
                "engines.gromacs.modules / ld_library_path_prepend in machines.yaml"
            )
        for line in [x for x in out.splitlines() if _VERSION_LINES.search(x)][:8]:
            log.info(line.strip())
        self.plumed_enabled = bool(_PLUMED.search(out))

    # ------------------------------------------------------------------------------------------ calls
    def _log_count(self, path: Path) -> int:
        try:
            return path.read_text(errors="replace").count(WALLTIME_TEXT)
        except OSError:
            return 0

    def call(self, op: str, params: dict[str, Any], ctx) -> EngineCall:
        """Operations: version; grompp (label, mdp, conf, top, ndx, tpr, log, [ref], [cpt]); mdrun (label, name, [plumed],
        [checkpoint], [maxh], [cpi], [gpu_flags], [plumed_threads]); probe (label, log) in ptest/; convert-tpr (label, tpr,
        extend_ps, out, log); analysis only: extract-tpr (tpr, ndx, out, log), trjconv (tpr, trajectory, time_ps, out, log)."""
        gmx = self.command()
        label = str(params.get("label", op))
        if op == "version":
            return EngineCall(argv=gmx + ["--version"], stdout=VERSION_FILE, label="gmx --version")
        if op == "grompp":
            argv = gmx + ["grompp", "-f", str(params["mdp"]), "-c", str(params["conf"])]
            if params.get("ref"):
                argv += ["-r", str(params["ref"])]
            if params.get("cpt"):
                argv += ["-t", str(params["cpt"])]
            argv += ["-p", str(params["top"]), "-n", str(params["ndx"]), "-o", str(params["tpr"]), "-maxwarn", "999"]
            return EngineCall(argv=argv, stdout=str(params["log"]), label=label)
        env = {}
        if params.get("plumed_threads"):
            env["PLUMED_NUM_THREADS"] = str(params["plumed_threads"])
        if op == "mdrun":
            name = str(params["name"])
            argv = gmx + ["mdrun", "-s", f"{name}.tpr", "-deffnm", name]
            if params.get("plumed"):
                argv += ["-plumed", str(params["plumed"])]
            if params.get("checkpoint"):
                argv += ["-cpt", "15"]
            if params.get("maxh") is not None:
                argv += ["-maxh", f"{float(params['maxh']):.3f}"]
            if params.get("cpi"):
                argv += ["-cpi", str(params["cpi"]), "-append"]
            argv += self.parallel_flags() + list(params.get("gpu_flags", []))
            engine_log = ctx.path(f"{name}.log")
            self._walltime_before[str(engine_log)] = self._log_count(engine_log)
            return EngineCall(argv=argv, env=env, label=label)  # output goes to the job log, as in the legacy driver
        if op == "probe":
            argv = gmx + ["mdrun", "-s", "ptest.tpr", "-deffnm", "ptest", "-nsteps", "2", "-plumed", "plumed.dat"]
            argv += ["-ntomp", "4"] + ([] if self.is_mpi() else ["-ntmpi", "1"]) + ["-nb", "cpu", "-pme", "cpu"]
            return EngineCall(argv=argv, cwd="ptest", env=env, stdout=str(params["log"]), label=label)
        if op == "convert-tpr":
            argv = gmx + ["convert-tpr", "-s", str(params["tpr"]), "-extend", _number(params["extend_ps"])]
            argv += ["-o", str(params["out"])]
            return EngineCall(argv=argv, stdout=str(params["log"]), label=label)
        if op == "extract-tpr":  # analysis: a .tpr of the index group given on stdin
            argv = gmx + ["convert-tpr", "-s", str(params["tpr"]), "-n", str(params["ndx"]), "-o", str(params["out"])]
            return EngineCall(argv=argv, stdout=str(params["log"]), label=label)
        if op == "trjconv":  # analysis: one whole, centred frame; the groups (centre, output) are given on stdin
            argv = gmx + ["trjconv", "-s", str(params["tpr"]), "-f", str(params["trajectory"])]
            argv += [
                "-dump",
                str(params["time_ps"]),
                "-pbc",
                "mol",
                "-center",
                "-ur",
                "compact",
                "-o",
                str(params["out"]),
            ]
            return EngineCall(argv=argv, stdout=str(params["log"]), label=label)
        raise MdjobsError(f"gromacs adapter has no operation '{op}'")

    def wall_time_stop(self, result, ctx) -> bool:
        """mdrun stopped at -maxh: its log has one more 'Run time exceeded' than before the call (legacy test)."""
        if "-deffnm" not in result.argv:
            return False
        name = result.argv[result.argv.index("-deffnm") + 1]
        engine_log = Path(result.cwd) / f"{name}.log"
        return self._log_count(engine_log) > self._walltime_before.get(str(engine_log), 0)
