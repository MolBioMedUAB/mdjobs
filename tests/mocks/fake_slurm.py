#!/usr/bin/env python3
"""Fake sbatch / squeue / sacct for the tests. `python fake_slurm.py <program> ARGS...`; the queue lives in
$FAKE_SLURM_DIR/queue.json as [{"id", "state", "args", "cwd", "dependency"}]. Jobs are never run. FAKE_SBATCH_FAIL=1 makes
sbatch fail, FAKE_SQUEUE_FAIL=1 makes squeue fail."""

import json
import os
import sys

ACTIVE = ("PENDING", "RUNNING")


def queue_path():
    return os.path.join(os.environ["FAKE_SLURM_DIR"], "queue.json")


def load():
    try:
        with open(queue_path()) as fh:
            return json.load(fh)
    except FileNotFoundError:
        return []


def save(jobs):
    with open(queue_path(), "w") as fh:
        json.dump(jobs, fh)


def sbatch(args):
    if os.environ.get("FAKE_SBATCH_FAIL"):
        print("sbatch: error: Batch job submission failed", file=sys.stderr)
        return 1
    dependency = None
    rest = []
    for a in args:
        if a.startswith("--dependency="):
            dependency = a.split("=", 1)[1]
        elif a != "--parsable":
            rest.append(a)
    if not os.path.isfile(rest[0]):
        print(f"sbatch: error: no such script {rest[0]}", file=sys.stderr)
        return 1
    jobs = load()
    job_id = str(1000 + len(jobs) + 1)
    jobs.append({"id": job_id, "state": "PENDING", "args": rest, "cwd": os.getcwd(), "dependency": dependency})
    save(jobs)
    print(job_id)
    return 0


def value(args, flag):
    return args[args.index(flag) + 1] if flag in args else None


def squeue(args):
    if os.environ.get("FAKE_SQUEUE_FAIL"):
        print("squeue: error: slurm_load_jobs: Socket timed out", file=sys.stderr)
        return 1
    ids = value(args, "-j")
    for job in load():
        if job["state"] in ACTIVE and (ids is None or job["id"] in ids.split(",")):
            print(job["id"], job["state"])
    return 0


def sacct(args):
    ids = value(args, "-j").split(",")
    for job in load():
        if job["id"] in ids and job["state"] not in ACTIVE:
            print(f"{job['id']}|{job['state']}")
    return 0


if __name__ == "__main__":
    sys.exit({"sbatch": sbatch, "squeue": squeue, "sacct": sacct}[sys.argv[1]](sys.argv[2:]))
