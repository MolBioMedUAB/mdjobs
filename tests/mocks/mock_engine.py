#!/usr/bin/env python3
"""Mock MD engine for the generic runner and the conformance suite (stdlib only, deterministic: no timestamps, no pids in outputs).

usage: mock_engine.py OP [--label L] [--in F] [--restart-in F] [--out F] [--steps N] [--seed S]
                         [--ckpt F] [--total N] [--maxh H] [--resume] [--variant V]
  run    write --out whose content is a digest of op, --in, --restart-in, --steps, --seed
  ckrun  checkpointed run: advance up to --total steps from --ckpt (resume) and write --out when finished.
         env MOCK_WALLTIME_UNITS=k makes each call advance at most k steps, print 'mock: Run time exceeded' and stop.
  probe  --variant V --out F: writes F non-empty unless V is in MOCK_REJECT_VARIANTS (comma list); then F is left empty,
         like a PLUMED COLVAR that was never written.

Environment knobs (all optional):
  MOCK_LOG=FILE          append one JSON line per call (argv, label)
  MOCK_FAIL_LABEL=NAME   exit 1 for the call with --label NAME
  MOCK_KILL_PARENT=NAME  after finishing the call with --label NAME, SIGKILL the parent process (the runner), simulating a crash
                         between stages. Only use it in a subprocess whose parent is the runner under test.
It refuses to run outside `mdjobs run` (MDJOBS_PHASE=run) so that tests can prove validate/build never start an engine.
"""

import argparse
import hashlib
import json
import os
import signal
import sys


def digest(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode())
        h.update(b"\0")
    return h.hexdigest()[:16]


def read(path):
    if not path:
        return ""
    with open(path) as fh:
        return fh.read()


def main(argv):
    if os.environ.get("MDJOBS_PHASE") != "run":
        print("mock_engine: called outside `mdjobs run` (MDJOBS_PHASE != run)", file=sys.stderr)
        return 99
    ap = argparse.ArgumentParser()
    ap.add_argument("op", choices=["run", "ckrun", "probe"])
    ap.add_argument("--label", default="")
    ap.add_argument("--in", dest="infile")
    ap.add_argument("--restart-in")
    ap.add_argument("--out")
    ap.add_argument("--steps", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--ckpt")
    ap.add_argument("--total", type=int, default=0)
    ap.add_argument("--maxh", type=float)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--variant")
    a = ap.parse_args(argv)
    if os.environ.get("MOCK_LOG"):
        with open(os.environ["MOCK_LOG"], "a") as fh:
            fh.write(json.dumps({"argv": argv, "label": a.label}) + "\n")
    if os.environ.get("MOCK_FAIL_LABEL") == a.label:
        print(f"mock_engine: injected failure in {a.label}", file=sys.stderr)
        return 1
    if a.op == "run":
        text = f"mock run steps={a.steps} seed={a.seed} digest={digest('run', read(a.infile), read(a.restart_in), str(a.steps), str(a.seed))}\n"
        open(a.out, "w").write(text)
        print(f"mock: run {a.label} wrote {a.out}")
    elif a.op == "ckrun":
        done = 0
        if a.resume and a.ckpt and os.path.exists(a.ckpt):
            done = int(read(a.ckpt).split("=")[1])
        limit = int(os.environ.get("MOCK_WALLTIME_UNITS", "0")) or None
        new_done = min(a.total, done + limit) if limit else a.total
        open(a.ckpt, "w").write(f"done={new_done}\n")
        if new_done < a.total:
            print("mock: Run time exceeded")
        else:
            open(a.out, "w").write(
                f"mock ckrun total={a.total} seed={a.seed} digest={digest('ckrun', read(a.infile), str(a.total), str(a.seed))}\n"
            )
            print(f"mock: ckrun {a.label} finished")
    else:
        if a.variant in [v for v in os.environ.get("MOCK_REJECT_VARIANTS", "").split(",") if v]:
            open(a.out, "w").close()
        else:
            open(a.out, "w").write(f"probe ok {a.variant}\n")
    if os.environ.get("MOCK_KILL_PARENT") == a.label:
        os.kill(os.getppid(), signal.SIGKILL)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
