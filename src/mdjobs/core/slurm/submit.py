"""Submit a built job directory: one job, or a chain of N jobs each starting after the previous one ended (afterany, as the
legacy submit_chain.sh; the runner resumes and a finished job exits at once). Ids are recorded in state.json."""

from __future__ import annotations

import shlex
from pathlib import Path

from .. import log
from ..errors import ConfigError, MdjobsError
from ..jobdir import recorded_ids
from ..proc import run_scheduler
from ..state import IDS_KEY, StateHandle, now_iso
from .queue import squeue
from .sbatch import LOG_DIR, SCRIPT_NAME


def queued_ids(workdir: Path) -> dict[str, str] | None:
    """Recorded ids that SLURM lists as queued or running; None when there are ids and squeue cannot be asked."""
    ids = recorded_ids(workdir)
    return squeue(ids) if ids else {}


def record(workdir: Path, job_id: str, *, smoke: bool) -> None:
    state = StateHandle(workdir / "state.json")
    state.data.setdefault(IDS_KEY, []).append(str(job_id))
    state.data["submitted"] = now_iso()
    if not smoke and state.data.get("status") != "running":
        state.data["status"] = "queued"
        for key in ("pid", "host"):
            state.data.pop(key, None)
    state.save()


def sbatch_argv(dependency: str | None, smoke: bool) -> list[str]:
    argv = ["sbatch", "--parsable"]
    if dependency:
        argv.append(f"--dependency=afterany:{dependency}")
    argv.append(SCRIPT_NAME)
    if smoke:
        argv.append("--smoke")
    return argv


def sbatch(workdir: Path, dependency: str | None = None, smoke: bool = False) -> str:
    """Submit once and record the id."""
    result = run_scheduler(sbatch_argv(dependency, smoke), cwd=workdir)
    if result is None:
        raise MdjobsError("sbatch not found: submit from a SLURM login node (or use --print to see the command)")
    if result.rc != 0 or not result.out.strip():
        raise MdjobsError(f"sbatch failed (rc={result.rc}): {(result.err or result.out).strip()}")
    job_id = result.out.strip().splitlines()[-1].split(";")[0]
    record(workdir, job_id, smoke=smoke)
    return job_id


def submit(workdir: Path, *, chain: int = 1, smoke: bool = False, print_only: bool = False) -> list[str]:
    """Returns the submitted ids, or with print_only the command lines."""
    if chain < 1:
        raise ConfigError("--chain needs a number of jobs of at least 1")
    if not (workdir / SCRIPT_NAME).is_file():
        raise ConfigError(f"{workdir / SCRIPT_NAME} not found: run `mdjobs build` first")
    if print_only:
        lines = [f"cd {shlex.quote(str(workdir))}"]
        for n in range(chain):
            lines.append(shlex.join(sbatch_argv(f"<id of job {n}>" if n else None, smoke)))
        return lines
    active = queued_ids(workdir)
    if active is None:
        raise ConfigError(
            f"{workdir}: squeue cannot be asked about its job(s) {', '.join(recorded_ids(workdir))}; not submitting more jobs "
            "blindly. Try again, or check by hand."
        )
    if active:
        listed = ", ".join(f"{i} ({s})" for i, s in active.items())
        raise ConfigError(f"{workdir}: already queued or running: {listed}. Wait, or scancel these jobs first.")
    (workdir / LOG_DIR).mkdir(exist_ok=True)
    ids: list[str] = []
    for _ in range(chain):
        ids.append(sbatch(workdir, ids[-1] if ids else None, smoke))
        log.info(f"submitted {ids[-1]}")
    return ids
