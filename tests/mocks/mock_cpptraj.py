#!/usr/bin/env python3
"""Mock cpptraj: `-i script` writes the files named by `trajout` and by `out FILE`. MOCK_CPPTRAJ_FAIL=1 exits 1."""

import os
import sys

if os.environ.get("MDJOBS_PHASE") not in ("run", "analyse"):
    sys.exit(99)
if os.environ.get("MOCK_CPPTRAJ_FAIL"):
    print("mock cpptraj failure")
    sys.exit(1)
with open(sys.argv[sys.argv.index("-i") + 1]) as fh:
    script = fh.read()
kept = "".join(
    f"{x}\n" for x in script.splitlines() if x.startswith(("trajin", "strip", "trajout"))
)  # no absolute paths
for line in script.splitlines():
    if line.startswith("trajout "):
        with open(line.split()[1], "w") as fh:
            fh.write("REMARK mock pdb\n" + kept)
for line in script.splitlines():  # `... out FILE` (distances, rmsd, radgyr, ...)
    words = line.split()
    if "out" in words[:-1]:
        with open(words[words.index("out") + 1], "a") as fh:
            fh.write(f"#mock {words[0]}\n")
