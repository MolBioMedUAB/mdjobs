"""The only place that starts external commands (CLAUDE.md §2 rule 4, §11).

- Refuses to start anything unless the process is inside `mdjobs run` (env MDJOBS_PHASE=run).
- Never uses a shell. Command strings that come from machines.yaml are `shlex.split` after formatting.
- Logs argv, cwd, start, end, rc and duration to commands.log.
- Supports a watchdog (a callback polled every N seconds that may kill the process) and signal forwarding.
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Sequence

from . import log
from .errors import EngineCallOutsideRun
from .state import now_iso

PHASE_ENV = "MDJOBS_PHASE"
PHASE_RUN = "run"
PHASE_ANALYSE = "analyse"  # `mdjobs analyse` may start analysis programs (gmx tools, cpptraj)

_current: subprocess.Popen | None = None
_current_lock = threading.RLock()  # reentrant: forward_signal runs inside a signal handler in the main thread
_SIGNALLED = "_mdjobs_signalled"  # set on a child that has been sent a forwarded signal


def split_command(template: str, **fmt: str) -> list[str]:
    """Format a command string from machines.yaml and split it with shlex (no shell)."""
    return shlex.split(template.format(**fmt) if fmt else template)


@dataclass
class EngineCall:
    """One external command, as declared by an engine adapter."""

    argv: list[str]
    cwd: str | None = None  # relative to the run directory, default = the run directory
    env: dict[str, str] = field(default_factory=dict)
    stdout: str | None = None  # file (relative to cwd) that receives stdout+stderr (appended)
    label: str = ""  # stage or purpose, for commands.log


@dataclass
class ProcResult:
    argv: list[str]
    cwd: str
    rc: int
    start: str
    end: str
    seconds: float
    stdout_path: str | None = None
    log_offset: int = 0  # size of stdout_path before this call (the log is appended to)
    killed_by_watch: bool = False
    signal_received: int | None = None  # a signal forwarded to the child while it ran

    @property
    def ok(self) -> bool:
        return self.rc == 0 and not self.killed_by_watch

    def new_output(self) -> str:
        """The part of stdout_path written by this call."""
        if not self.stdout_path:
            return ""
        try:
            with open(self.stdout_path, "rb") as fh:
                fh.seek(self.log_offset)
                return fh.read().decode(errors="replace")
        except OSError:
            return ""


def forward_signal(signum: int) -> bool:
    """Send `signum` to the running child, if any. Returns True if a child received it."""
    with _current_lock:
        proc = _current
    if proc is None or proc.poll() is not None:
        return False
    return _send(proc, signum)


def _send(proc: subprocess.Popen, signum: int) -> bool:
    try:
        setattr(proc, _SIGNALLED, True)
        proc.send_signal(signum)
    except (ProcessLookupError, OSError):
        return False
    return True


def run_command(
    call: EngineCall,
    *,
    rundir: str | Path,
    commands_log: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    watch: tuple[float, Callable[[subprocess.Popen], bool]] | None = None,
    timeout: float | None = None,
    stop_signal: Callable[[], int | None] | None = None,
    stdin_text: str | None = None,
) -> ProcResult:
    """`stop_signal()` returns the signal of a pending stop request: a signal that arrived before the child was registered
    (so forward_signal could not reach it) is delivered right after the start, once. `stdin_text` answers a program that
    asks for input (gmx group selections)."""
    if os.environ.get(PHASE_ENV) not in (PHASE_RUN, PHASE_ANALYSE):
        raise EngineCallOutsideRun(
            f"refusing to start {shlex.join(call.argv[:3])} ...: external commands run only inside `mdjobs run` and "
            "`mdjobs analyse` (validate, build, submit and status never execute an engine)."
        )
    global _current
    rundir = Path(rundir)
    cwd = str((rundir / call.cwd) if call.cwd else rundir)
    full_env = dict(os.environ)
    full_env.update(env or {})
    full_env.update(call.env)
    out_path = str(Path(cwd) / call.stdout) if call.stdout else None
    offset = 0
    out_fh = None
    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        offset = Path(out_path).stat().st_size if Path(out_path).exists() else 0
        out_fh = open(out_path, "ab")
    start_iso, t0 = now_iso(), time.monotonic()
    _log(commands_log, f"{start_iso} START cwd={cwd} label={call.label} :: {shlex.join(call.argv)}")
    killed = threading.Event()
    stop_watch = threading.Event()
    received: list[int] = []
    try:
        proc = subprocess.Popen(
            call.argv,
            cwd=cwd,
            env=full_env,
            stdout=out_fh if out_fh else None,
            stderr=subprocess.STDOUT if out_fh else None,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        )
        if stdin_text is not None:
            try:
                proc.stdin.write(stdin_text.encode())
                proc.stdin.close()
            except BrokenPipeError:
                pass  # it ended without reading: its exit code tells why
        with _current_lock:
            _current = proc
        pending = stop_signal() if stop_signal else None
        if pending and not getattr(proc, _SIGNALLED, False):
            _send(proc, pending)
        if watch:
            interval, fn = watch

            def _watcher() -> None:
                last_error = None
                while not stop_watch.wait(interval):
                    if proc.poll() is not None:
                        return
                    try:
                        stop = fn(proc)
                    except Exception as e:  # e.g. the output file is not there yet: keep watching
                        message = f"{type(e).__name__}: {e}"
                        if message != last_error:
                            log.watch(f"{call.label}: watchdog check failed ({message}); still watching")
                            last_error = message
                        continue
                    if stop:
                        killed.set()
                        _terminate(proc)
                        return

            threading.Thread(target=_watcher, daemon=True).start()
        rc = _wait(proc, timeout)
    finally:
        stop_watch.set()
        with _current_lock:
            _current = None
        if out_fh:
            out_fh.close()
    if rc < 0:
        received.append(-rc)
    t1 = time.monotonic()
    res = ProcResult(
        argv=list(call.argv),
        cwd=cwd,
        rc=rc,
        start=start_iso,
        end=now_iso(),
        seconds=round(t1 - t0, 3),
        stdout_path=out_path,
        log_offset=offset,
        killed_by_watch=killed.is_set(),
        signal_received=received[0] if received else None,
    )
    _log(
        commands_log,
        f"{res.end} END   rc={rc} seconds={res.seconds} label={call.label}"
        + (" killed_by_watchdog" if res.killed_by_watch else ""),
    )
    return res


WAIT_SLICE_S = 0.25


def _wait(proc: subprocess.Popen, timeout: float | None) -> int:
    """Wait for the child in short slices. A blocking waitpid() in the main thread is not interrupted when a signal is
    delivered to another thread (e.g. the watchdog), and CPython runs Python-level signal handlers only in the main thread:
    a SIGTERM would then be handled only after the engine ended. Slicing returns to the interpreter regularly."""
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        left = WAIT_SLICE_S if deadline is None else min(WAIT_SLICE_S, deadline - time.monotonic())
        if left <= 0:
            _terminate(proc)
            return proc.returncode if proc.returncode is not None else -signal.SIGKILL
        try:
            return proc.wait(timeout=left)
        except subprocess.TimeoutExpired:
            continue


def _terminate(proc: subprocess.Popen, grace: float = 10.0) -> None:
    try:
        proc.terminate()
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    except (ProcessLookupError, OSError):
        pass


def _log(path: str | Path | None, line: str) -> None:
    if not path:
        return
    with open(path, "a") as fh:
        fh.write(line + "\n")


# --------------------------------------------------------------------------------------------- scheduler clients
SCHEDULER_COMMANDS = ("sbatch", "squeue", "sacct", "scancel")


@dataclass
class SchedulerResult:
    rc: int
    out: str
    err: str


def run_scheduler(
    argv: Sequence[str], *, cwd: str | Path | None = None, timeout: float = 120
) -> SchedulerResult | None:
    """A SLURM client command (submit, status, auto-resubmit). Allowed outside `mdjobs run`, and only these programs: an MD
    engine can never be started this way. None when the program is not on PATH."""
    if os.path.basename(argv[0]) not in SCHEDULER_COMMANDS:
        raise EngineCallOutsideRun(f"not a scheduler command: {argv[0]}")
    try:
        done = subprocess.run(
            list(argv), cwd=cwd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, check=False
        )
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired:
        return SchedulerResult(124, "", f"{argv[0]} did not answer within {timeout:g} s")
    return SchedulerResult(done.returncode, done.stdout, done.stderr)


def spawn_self(args: Sequence[str], log_path: str | Path) -> int:
    """Run `mdjobs <args>` in the background, detached from this terminal (legacy setsid nohup), output in log_path."""
    env = dict(os.environ, MDJOBS_DETACHED="1")
    with open(log_path, "ab") as fh:
        child = subprocess.Popen(
            [sys.executable, "-m", "mdjobs", *args],
            stdout=fh,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        )
    return child.pid


def argv_str(argv: Sequence[str]) -> str:
    return shlex.join(argv)
