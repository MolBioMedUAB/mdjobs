"""What `mdjobs status` shows: one row per job directory, from its files, state.json and the SLURM queue. Reads only."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import load_job
from .errors import ConfigError, MdjobsError
from .jobdir import RESOLVED_FILE, load_resolved, recorded_ids
from .slurm.queue import sacct, squeue
from .state import StateHandle

SKIPPED_DIRS = (".replaced", "dryrun", "inputs", "logs", ".git")


def find_job_dirs(root: Path, depth: int = 4) -> list[Path]:
    """Job directories at or below `root` (those holding job.resolved.yaml)."""
    if (root / RESOLVED_FILE).is_file():
        return [root]
    if depth <= 0:
        return []
    out: list[Path] = []
    try:
        children = sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return []
    for child in children:
        if child.name not in SKIPPED_DIRS and not child.name.isdigit():  # <jobid>/ archives hold copies
            out += find_job_dirs(child, depth - 1)
    return out


def target_dirs(
    targets: Sequence[Path], *, machines_file: Path | None = None, machine: str | None = None
) -> list[Path]:
    """Job directories of the targets: a job directory, a folder holding some, or a job YAML (its workdir)."""
    if not targets:
        return find_job_dirs(Path.cwd())
    out: list[Path] = []
    for target in targets:
        if target.is_file():
            out.append(load_job(target, machines_file=machines_file, machine_name=machine).job.workdir)
        elif target.is_dir():
            found = find_job_dirs(target.resolve())
            if not found:
                raise ConfigError(f"{target}: no job directory (job.resolved.yaml) in it")
            out += found
        else:
            raise ConfigError(f"{target} does not exist")
    return list(dict.fromkeys(out))


def describe(workdir: Path) -> dict[str, Any]:
    row: dict[str, Any] = {"workdir": str(workdir), "job": workdir.name, "method": "", "machine": ""}
    row |= {"state": "not built", "stage": "", "progress": "", "last_exit": None, "updated": None, "ids": []}
    row["accounting"] = False
    if not (workdir / RESOLVED_FILE).is_file():
        return row
    try:
        rj = load_resolved(workdir)
        row |= {"job": rj.job.name, "method": rj.plugin.name, "machine": rj.machine_name}
        row["accounting"] = rj.machine.accounting
        data = StateHandle(workdir / "state.json").data
        row |= {"state": data.get("status", "new"), "last_exit": data.get("last_exit"), "updated": data.get("updated")}
        row["ids"] = recorded_ids(workdir)
        progress = rj.plugin.progress(workdir)
        row["stage"] = (
            "finished" if progress.finished else f"{progress.stage} ({progress.index + 1}/{progress.n_stages})"
        )
        if progress.done is not None and progress.total:
            row["progress"] = f"{progress.done:g}/{progress.total:g} {progress.unit}".rstrip()
        if progress.verdicts:
            row["verdicts"] = progress.verdicts
        # a staged job whose results are elsewhere: the files here do not show how far it is, the job's report does
        if data.get("results_dir") not in (None, str(workdir)) and data.get("staged_progress"):
            row |= data["staged_progress"]
    except (MdjobsError, OSError, ValueError) as e:  # one broken job must not hide the others
        row["state"] = f"unreadable: {e}".splitlines()[0][:80]
    return row


def add_queue(rows: list[dict[str, Any]]) -> None:
    """The SLURM column: what squeue lists for the job's ids, else (with accounting) how its last id ended."""
    every = [i for row in rows for i in row["ids"]]
    listed = squeue(every) if every else {}
    ended = [row["ids"][-1] for row in rows if row["ids"] and row["accounting"] and not _mine(row, listed)]
    done = sacct(ended) if ended else {}
    for row in rows:
        mine = _mine(row, listed)
        if mine:
            running = [i for i, s in mine.items() if s == "RUNNING"]
            first = running[0] if running else next(iter(mine))
            more = f" +{len(mine) - 1}" if len(mine) > 1 else ""
            row["slurm"] = f"{first} {mine[first]}{more}"
        elif not row["ids"]:
            row["slurm"] = ""
        else:
            last = row["ids"][-1]
            unknown = "?" if listed is None else "ended"
            row["slurm"] = f"{last} {done.get(last, unknown)}"


def _mine(row: dict[str, Any], listed: dict[str, str] | None) -> dict[str, str]:
    return {i: listed[i] for i in row["ids"] if listed and i in listed}


def age(updated: str | None, now: datetime | None = None) -> str:
    if not updated:
        return ""
    try:
        then = datetime.strptime(updated, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return ""
    seconds = max(0, int(((now or datetime.now(timezone.utc)) - then).total_seconds()))
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 2 * 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


COLUMNS = ("job", "method", "machine", "state", "stage", "progress", "last_exit", "slurm", "age")
TITLES = ("job", "method", "machine", "state", "stage", "progress", "exit", "SLURM", "age")


def table(rows: Sequence[dict[str, Any]]) -> str:
    cells = [list(TITLES)]
    for row in rows:
        values = dict(row, age=age(row.get("updated")))
        cells.append(["" if values.get(c) is None else str(values.get(c, "")) for c in COLUMNS])
    widths = [max(len(line[i]) for line in cells) for i in range(len(COLUMNS))]
    return "\n".join("  ".join(v.ljust(w) for v, w in zip(line, widths, strict=True)).rstrip() for line in cells)
