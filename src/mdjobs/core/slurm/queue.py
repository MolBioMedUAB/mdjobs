"""What SLURM says about job ids: squeue (queued/running) and sacct (finished, where accounting is enabled)."""

from __future__ import annotations

import os
from collections.abc import Sequence

from ..proc import run_scheduler


def squeue(ids: Sequence[str]) -> dict[str, str] | None:
    """{id: STATE} for the ids squeue still lists. None when squeue is not available or does not answer."""
    wanted = [str(i) for i in ids]
    if not wanted:
        return {}
    user = os.environ.get("USER")
    # listing the user's jobs avoids the error squeue gives for ids it has forgotten
    argv = ["squeue", "-h", "-o", "%i %T"] + (["-u", user] if user else ["-j", ",".join(wanted)])
    result = run_scheduler(argv)
    if result is None:
        return None
    if result.rc != 0:
        return {} if "Invalid job id" in result.err else None
    out = {}
    for line in result.out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in wanted:
            out[parts[0]] = parts[1]
    return out


def sacct(ids: Sequence[str]) -> dict[str, str]:
    """{id: STATE} from accounting; empty when sacct is not available."""
    wanted = [str(i) for i in ids]
    if not wanted:
        return {}
    result = run_scheduler(["sacct", "-n", "-P", "-X", "-o", "JobIDRaw,State", "-j", ",".join(wanted)])
    if result is None or result.rc != 0:
        return {}
    out = {}
    for line in result.out.splitlines():
        parts = line.split("|")
        if len(parts) >= 2 and parts[0] in wanted:
            out[parts[0]] = parts[1].split()[0] if parts[1] else "?"
    return out
