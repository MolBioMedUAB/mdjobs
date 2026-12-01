"""state.json: a report written only by the runner (and submit). The files on disk stay authoritative (CLAUDE.md §6)."""

from __future__ import annotations

import fcntl
import json
import os
import socket
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import log

STATE_VERSION = 1
RUN_LOCK = ".mdjobs.lock"  # held by `mdjobs run` for as long as it works in a job directory
SMOKE_LOCK = ".mdjobs.smoke.lock"  # the same for `mdjobs run --smoke`
IDS_KEY = "slurm_ids"  # every SLURM job id submitted for this directory


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_text(path: str | Path, text: str) -> None:
    """Write `text` to `path` so that a crash leaves either the old or the new file (tmp + fsync + os.replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class StateHandle:
    """Read/modify/write access to <rundir>/state.json. Every mutator saves atomically."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.data: dict[str, Any] = self._load()

    # ---- io
    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text())
            if isinstance(data, dict) and data.get("version") == STATE_VERSION:
                return data
        except FileNotFoundError:
            pass
        except (ValueError, OSError):
            pass  # corrupt or unreadable: state.json is only a report, start a fresh one
        return {"version": STATE_VERSION, "status": "new", "stages": {}, "verdicts": {}, "last_exit": None}

    def save(self) -> None:
        self.data["updated"] = now_iso()
        try:  # ids recorded by another process meanwhile (submit --chain while the first job starts) are kept
            on_disk = json.loads(self.path.read_text()).get(IDS_KEY)
        except (OSError, ValueError, AttributeError):
            on_disk = None
        if on_disk:
            self.data[IDS_KEY] = list(dict.fromkeys([*on_disk, *self.data.get(IDS_KEY, [])]))
        atomic_write_text(self.path, json.dumps(self.data, indent=2, sort_keys=True) + "\n")

    # ---- job level
    def set_status(self, status: str, **extra: Any) -> None:
        self.data["status"] = status
        self.data.update(extra)
        self.save()

    def mark_running(self, **meta: Any) -> None:
        self.data.update(meta)
        self.data.update(status="running", pid=os.getpid(), host=socket.gethostname(), started=now_iso())
        self.save()

    def finish(self, status: str, exit_code: int) -> None:
        self.data.update(status=status, last_exit=int(exit_code), ended=now_iso())
        self.data.pop("pid", None)
        self.save()

    # ---- stages
    def stage(self, name: str) -> dict[str, Any]:
        return self.data["stages"].setdefault(name, {})

    def set_stage(self, name: str, status: str, **extra: Any) -> None:
        rec = self.stage(name)
        rec["status"] = status
        rec.update(extra)
        self.save()

    # ---- check verdicts (cached; the files remain authoritative)
    def verdict(self, name: str) -> dict[str, Any] | None:
        return self.data["verdicts"].get(name)

    def set_verdict(self, name: str, verdict: str, fingerprint: str, message: str, exit_code: int = 0) -> None:
        self.data["verdicts"][name] = {
            "verdict": verdict,
            "fingerprint": fingerprint,
            "message": message,
            "exit_code": int(exit_code),
            "time": now_iso(),
        }
        self.save()

    def clear_verdict(self, name: str) -> None:
        if self.data["verdicts"].pop(name, None) is not None:
            self.save()


class RunLock:
    """An exclusive flock on a small file. The kernel releases it when the process ends, however it ends, so a crashed or
    killed runner never leaves a stale lock. The file itself stays. On a filesystem without flock a warning is printed."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._fh = None

    def acquire(self) -> bool:
        fh = open(self.path, "a")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.close()
            return False
        except OSError as e:
            log.warn(f"file locking is not available for {self.path} ({e}); concurrent runs are not detected")
        self._fh = fh
        return True

    def release(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None


def lock_held(path: str | Path) -> bool:
    """True when another open file description holds the lock. Never creates the file."""
    path = Path(path)
    if not path.exists():
        return False
    lock = RunLock(path)
    try:
        if not lock.acquire():
            return True
    except OSError:
        return False
    lock.release()
    return False


def is_job_active(state_path: str | Path) -> tuple[bool, str]:
    """(active, reason). A job counts as active when state.json says queued/running, unless the runner process
    that wrote it is demonstrably dead on this host (a stale record after a kill)."""
    try:
        data = json.loads(Path(state_path).read_text())
    except (FileNotFoundError, ValueError, OSError):
        return False, ""
    status = data.get("status")
    if status not in ("queued", "running"):
        return False, ""
    host, pid = data.get("host"), data.get("pid")
    if status == "running" and host == socket.gethostname() and isinstance(pid, int):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False, f"stale 'running' record (pid {pid} is gone)"
        except PermissionError:
            pass
    return True, f"state.json says '{status}'" + (f" (host {host}, pid {pid})" if host else "")
