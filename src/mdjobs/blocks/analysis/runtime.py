"""How `mdjobs analyse` runs: nice and one thread on machines that ask for it (CLAUDE.md §8: never take cores from the GPU
jobs), optionally detached in the background; and starting an analysis program of an engine."""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path

from ...core import machines
from ...core.errors import MdjobsError
from ...core.proc import PHASE_ANALYSE, PHASE_ENV, EngineCall, ProcResult, run_command, spawn_self

FLAGS = ("--nice", "--detach", "--foreground")


def current_machine():
    """The machine this runs on, or None (analysis works without a machines.yaml)."""
    try:
        return machines.detect_machine(None, None).machine
    except MdjobsError:
        return None


def prepare(args: list[str], command: list[str]) -> list[str] | None:
    """Handle --nice / --detach / --foreground and the machine's analysis settings. Returns the remaining arguments, or None
    when the work was started in the background (nothing left to do here)."""
    flags = {f for f in FLAGS if f in args}
    rest = [a for a in args if a not in FLAGS]
    machine = current_machine()
    settings = machine.analysis if machine else None
    detach = "--detach" in flags or bool(settings and settings.detach and "--foreground" not in flags)
    interactive = {"-h", "--help", "--print"} & set(rest)  # the answer is wanted here, not in a log file
    if detach and not interactive and not os.environ.get("MDJOBS_DETACHED"):
        name = "-".join(command[1:]) or "analyse"
        log_path = Path(f"mdjobs-{name}-{time.strftime('%Y%m%d-%H%M%S')}.log")
        pid = spawn_self([*command, *rest, *(["--nice"] if "--nice" in flags else [])], log_path)
        print(f"running in the background (pid {pid}); follow it with: tail -f {log_path}")
        return None
    niceness = 19 if "--nice" in flags else (settings.nice if settings else None)
    threads = settings.omp_threads if settings else None
    if niceness:
        with contextlib.suppress(OSError):
            os.nice(niceness)
    if niceness or threads:
        os.environ["OMP_NUM_THREADS"] = str(threads or 1)  # before numpy is imported
    return rest


def run_program(
    call: EngineCall, rundir: Path, env: dict[str, str] | None = None, stdin_text: str | None = None
) -> ProcResult:
    """An analysis program in `rundir`, logged to its commands.log like every external command."""
    before = os.environ.get(PHASE_ENV)
    os.environ[PHASE_ENV] = PHASE_ANALYSE
    try:
        return run_command(call, rundir=rundir, commands_log=rundir / "commands.log", env=env, stdin_text=stdin_text)
    finally:
        if before is None:
            os.environ.pop(PHASE_ENV, None)
        else:
            os.environ[PHASE_ENV] = before
