#!/usr/bin/env python3
"""Mock gmx for the test suite (stdlib only, deterministic): --version, grompp, mdrun (with -plumed), convert-tpr, trjconv.

A .tpr is JSON; mdrun writes NAME.cpt (not for minimisation), NAME.log/.xtc/.edr, and NAME.gro only when the last step is
reached (as real mdrun does). With -plumed it writes the PRINT files, State.data and Kernels.data.

Environment knobs:
  MOCK_LOG=FILE            append {"argv", "label", "cwd"} per call (not for --version)
  MOCK_FAIL_LABEL=NAME     exit 1 for that call (labels: grompp_<stem>, <deffnm>, ptest, convert-tpr)
  MOCK_KILL_PARENT=NAME    after that call, SIGKILL the parent process (a crash between stages)
  MOCK_SIGNAL_PARENT=NAME  during that mdrun, SIGTERM the parent, wait for the forwarded SIGTERM, stop half way
  MOCK_PARTIAL_GRO=1       ... and write a .gro anyway (a misbehaving engine)
  MOCK_WALLTIME_UNITS=k    an mdrun with -maxh advances at most k steps and prints 'Run time exceeded'
  MOCK_REJECT_VARIANTS=..  comma list of 'HA1 helix.lessthan'-like PLUMED variants that mdrun rejects
  MOCK_GROMPP_NET_CHARGE=1 grompp prints the Ewald net-charge warning
  MOCK_GROMPP_WARN=NAME    grompp of that call prints one more warning
  MOCK_GMX_NO_PLUMED=1     --version reports no PLUMED support
  MOCK_GMX_GLIBCXX=DIR     --version fails with a GLIBCXX error unless DIR is on LD_LIBRARY_PATH
"""

import hashlib
import json
import os
import re
import signal
import sys
import time

WALLTIME_LINE = "mock: Run time exceeded"


def digest(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode())
        h.update(b"\0")
    return h.hexdigest()[:12]


def read(path):
    with open(path) as fh:
        return fh.read()


def write(path, text, mode="w"):
    with open(path, mode) as fh:
        fh.write(text)


def flags(argv):
    out, i = {}, 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("-"):
            if i + 1 < len(argv) and not re.match(r"^-[A-Za-z_]", argv[i + 1]):
                out[a] = argv[i + 1]
                i += 2
                continue
            out[a] = True
        i += 1
    return out


def version():
    need = os.environ.get("MOCK_GMX_GLIBCXX")
    if need and need not in os.environ.get("LD_LIBRARY_PATH", ""):
        print("gmx: /lib64/libstdc++.so.6: version `GLIBCXX_3.4.32' not found")
        return 1
    print("GROMACS version:    2026.1-mock")
    print("Precision:          mixed")
    print("MPI library:        thread_mpi")
    print("GPU support:        CUDA")
    print("Plumed support:      " + ("disabled" if os.environ.get("MOCK_GMX_NO_PLUMED") else "enabled"))
    return 0


def mdp_values(text):
    values = {}
    for line in text.splitlines():
        line = line.split(";", 1)[0]
        if "=" in line:
            k, v = line.split("=", 1)
            values[k.strip().replace("_", "-").lower()] = v.strip()
    return values


def grompp(f, label):
    for flag in ("-f", "-c", "-p", "-n"):
        read(f[flag])
    mdp = read(f["-f"])
    values = mdp_values(mdp)
    cpt = read(f["-t"]) if "-t" in f else ""
    if "-r" in f:
        read(f["-r"])
    tpr = {
        "nsteps": int(values.get("nsteps", "0")),
        "dt": float(values.get("dt", "0.001")),
        "integrator": values.get("integrator", "md"),
        "seed": values.get("ld-seed", ""),
        "conf": f["-c"],  # as given: relative to the run directory
        "digest": digest(mdp, read(f["-c"]), cpt, read(f["-p"])),
    }
    write(f["-o"], json.dumps(tpr, sort_keys=True) + "\n")
    # real grompp always prints notes; the legacy driver even needs one (its `grep ... | head` fails under pipefail otherwise)
    print(f"NOTE 1 [file {f['-f']}]:\n  mock note: the Verlet buffer was set as a real grompp would")
    count = 0
    if os.environ.get("MOCK_GROMPP_NET_CHARGE"):
        count += 1
        print(f"WARNING {count} [file topol.top, line 1]:")
        print("  You are using Ewald electrostatics in a system with net charge.")
    if os.environ.get("MOCK_GROMPP_WARN") == label:
        count += 1
        print(f"WARNING {count} [file topol.top, line 2]:\n  something is odd")
    print(f"mock grompp: wrote {f['-o']}")
    return 0


def checkpoint_step(path):
    return json.loads(read(path))["step"]


def plumed_variant(plumed):
    args = next((line for line in plumed.splitlines() if line.startswith("PRINT")), "")
    m = re.search(r"ARG=([^, \n]+)", args)
    cvarg = m.group(1) if m else ""
    gly = "HA1"
    if os.path.exists("molinfo_helix.pdb"):
        for line in read("molinfo_helix.pdb").splitlines():
            if line[17:20] == "GLY" and line[12:16].strip().startswith("HA"):
                gly = line[12:16].strip()
    return f"{gly} {cvarg.replace('helix2', 'helix')}"


def run_plumed(path, step, dt, fresh):
    plumed = read(path)
    restart = plumed.startswith("RESTART")
    if "STATE_RFILE=State.data" in plumed:
        read("State.data")
    for line in plumed.splitlines():
        if not line.startswith("PRINT"):
            continue
        target = re.search(r"FILE=(\S+)", line).group(1)
        args = re.search(r"ARG=(\S+)", line).group(1).split(",")
        row = f" {step * dt:.3f} " + " ".join("1.0" for _ in args) + "\n"
        if restart and os.path.exists(target):
            write(target, row, "a")
        else:
            header = "#! FIELDS time " + " ".join(args) + "\n"
            first = " 0.000 " + " ".join("0.5" for _ in args) + "\n" if fresh else ""
            write(target, header + first + row)
    if "metad: METAD " in plumed:
        if restart:
            read("HILLS")
        write("HILLS", f"mock hills up to step {step}\n")
    if "OPES_METAD" in plumed:
        write("State.data", f"mock opes state at step {step}\n")
        write("Kernels.data", f"mock kernels up to step {step}\n")


def mdrun(f, label):
    name = f["-deffnm"]
    tpr = json.loads(read(f["-s"]))
    total = int(f["-nsteps"]) if "-nsteps" in f else tpr["nsteps"]
    probe = "-nsteps" in f
    start = checkpoint_step(f["-cpi"]) if "-cpi" in f else 0
    if "-plumed" in f:
        plumed = read(f["-plumed"])
        rejected = [v.strip() for v in os.environ.get("MOCK_REJECT_VARIANTS", "").split(",") if v.strip()]
        if probe and plumed_variant(plumed) in rejected:
            print(f"mock: PLUMED error, variant {plumed_variant(plumed)} not understood")
            return 1
    stop_now = os.environ.get("MOCK_SIGNAL_PARENT") == label
    if stop_now:
        received = []
        signal.signal(signal.SIGTERM, lambda *_: received.append(True))
        os.kill(os.getppid(), signal.SIGTERM)
        deadline = time.time() + 20
        while not received and time.time() < deadline:
            time.sleep(0.05)
    if start >= total and not probe:  # a finished run: only the final coordinates are (re)written
        if not os.path.exists(name + ".gro"):
            final_gro(name, tpr, total)
        print(f"mock: {name} has already reached step {total}")
        return 0
    new = total
    limit = int(os.environ.get("MOCK_WALLTIME_UNITS", "0"))
    if "-maxh" in f and limit:
        new = min(total, start + limit)
    if stop_now:
        new = start + max(0, (total - start) // 2)
    write(name + ".log", f"mock {name} step {new}\n", "a" if "-append" in f else "w")
    write(name + ".xtc", f"frame {new}\n", "a" if "-append" in f else "w")
    write(name + ".edr", f"energies {new}\n", "a" if "-append" in f else "w")
    if tpr["integrator"] != "steep":
        write(name + ".cpt", json.dumps({"step": new}) + "\n")
    if "-plumed" in f:
        run_plumed(f["-plumed"], new, tpr["dt"], start == 0)
    if new >= total or (stop_now and os.environ.get("MOCK_PARTIAL_GRO")):
        final_gro(name, tpr, new)
    if new < total and not stop_now:
        write(name + ".log", WALLTIME_LINE + "\n", "a")
        print(WALLTIME_LINE)
    print(f"mock: mdrun {name} reached step {new} of {total}")
    return 0


def final_gro(name, tpr, step):
    conf = tpr["conf"] if os.path.exists(tpr["conf"]) else os.path.join("..", tpr["conf"])  # the probe runs in ptest/
    lines = read(conf).splitlines()
    lines[0] = f"mock {name} step {step} {tpr['digest']}"
    write(name + ".gro", "\n".join(lines) + "\n")


def trjconv(f):
    groups = sys.stdin.read().split()
    read(f["-s"])
    read(f["-f"])
    write(f["-o"], f"REMARK mock frame at {f['-dump']} ps, groups {' '.join(groups)}\n")
    return 0


def convert_tpr(f):
    tpr = json.loads(read(f["-s"]))
    if "-n" in f:  # extract an index group (analysis): the group name comes on stdin
        read(f["-n"])
        tpr["group"] = sys.stdin.read().split()
    else:
        tpr["nsteps"] += int(round(float(f["-extend"]) / tpr["dt"]))
    write(f["-o"], json.dumps(tpr, sort_keys=True) + "\n")
    return 0


def main(argv):
    if os.environ.get("MDJOBS_PHASE") not in ("run", "analyse"):
        print("mock_gmx: called outside `mdjobs run`/`analyse` (MDJOBS_PHASE)", file=sys.stderr)
        return 99
    if argv[:1] == ["--version"]:
        return version()
    op, f = argv[0], flags(argv[1:])
    if op == "grompp":
        label = "grompp_" + os.path.splitext(os.path.basename(f["-o"]))[0]
    elif op == "mdrun":
        label = f["-deffnm"]
    else:
        label = op
    if os.environ.get("MOCK_LOG"):
        write(os.environ["MOCK_LOG"], json.dumps({"argv": argv, "label": label, "cwd": os.getcwd()}) + "\n", "a")
    if os.environ.get("MOCK_FAIL_LABEL") == label:
        print(f"mock_gmx: injected failure in {label}", file=sys.stderr)
        return 1
    if op == "grompp":
        rc = grompp(f, label)
    elif op == "mdrun":
        rc = mdrun(f, label)
    elif op == "convert-tpr":
        rc = convert_tpr(f)
    elif op == "trjconv":
        rc = trjconv(f)
    else:
        print(f"mock_gmx: unknown command {op}", file=sys.stderr)
        return 2
    sys.stdout.flush()
    if os.environ.get("MOCK_KILL_PARENT") == label:
        os.kill(os.getppid(), signal.SIGKILL)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
