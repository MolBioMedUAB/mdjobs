#!/usr/bin/env python3
"""Mock pmemd / pmemd.cuda (no physics), a deterministic port of gamd_pipeline/tests/mock_pmemd.py: parses the namelist, enforces
the GaMD and -ref rules, writes .out/.rst7/.nc/.mdinfo (+ gamd.log, gamd-restart.dat). Refuses to run outside `mdjobs run`.

Environment knobs (STAGE values are substrings of the -i file name):
  MOCK_LOG=FILE                    one JSON line per call (argv, label)
  MOCK_KILL_PARENT=NAME            after the call of stage NAME, SIGKILL the parent (the runner): a crash between stages
  MOCK_FAIL_STAGE=S                exit 1
  MOCK_BLOWUP_STAGE=S              second half of the output: VOLUME ****, density 0.515
  MOCK_SLOW_BLOWUP_STAGE=S         the same, then stays alive MOCK_SLOW_SECONDS (20): the watchdog must stop it
  MOCK_LOW_DENSITY_STAGE=S         density 0.5 without any overflow
  MOCK_NAN_STAGE=S                 a NaN in the output
  MOCK_NO_RESTART_STAGE=S          exit 0 without writing the restart
  MOCK_BOX_STAGE=S MOCK_BOX_TIMES=n  the first n calls of S stop with the box-change message (after writing a restart)
  MOCK_BOX_DELAY=seconds           before that restart is written (old bash compares file times in whole seconds)
  MOCK_NO_GAMD_RESTART=1           the GaMD equilibration writes no gamd-restart.dat
  MOCK_REWRITE_GAMD_RESTART=1      production rewrites gamd-restart.dat
  MOCK_RELAX_NS=T MOCK_T_OFFSET_NS the total energy relaxes linearly until T ns (gate failures)
"""

import hashlib
import json
import os
import random
import re
import signal
import sys
import time

BOX = "ERROR: Periodic box dimensions have changed too much from their initial values."


def main(a):
    if os.environ.get("MDJOBS_PHASE") != "run":
        print("mock_pmemd: called outside `mdjobs run`", file=sys.stderr)
        return 99

    def g(k):
        return a[a.index(k) + 1] if k in a else None

    inp, out_path, rst, crd, traj = g("-i"), g("-o"), g("-r"), g("-c"), g("-x")
    label = os.path.basename(inp)[: -len(".mdin")]
    if os.environ.get("MOCK_LOG"):
        with open(os.environ["MOCK_LOG"], "a") as fh:
            fh.write(json.dumps({"argv": a, "label": label}) + "\n")
    with open(inp) as fh:
        text = fh.read()

    def kv(k, default=None):
        m = re.search(r"(?:^|[\s,])" + k + r"=\s*([-0-9.eE]+|'[^']*')", text)
        return m[1] if m else default

    def hit(var):
        return os.environ.get(var) and os.environ[var] in inp

    if hit("MOCK_FAIL_STAGE"):
        sys.stderr.write("ERROR: mock failure\n")
        return 1
    t0 = 0.0
    try:
        with open(crd) as fh:
            t0 = float(re.search(r"mock t=([-0-9.]+)", fh.readline()).group(1))
    except (OSError, AttributeError):
        pass
    imin = int(kv("imin", 0))
    nst = int(float(kv("nstlim", 0))) if not imin else 0
    out = [f"MOCK pmemd  input {label}"]
    if (kv("ntr") == "1") != ("-ref" in a):
        with open(out_path, "w") as fh:
            fh.write("\n".join(out + ["ERROR ntr / -ref mismatch"]))
        return 2
    if hit("MOCK_BOX_STAGE"):
        counter = f".mock_box_{label}"
        seen = int(open(counter).read()) if os.path.exists(counter) else 0
        if seen < int(os.environ.get("MOCK_BOX_TIMES", "1")):
            with open(counter, "w") as fh:
                fh.write(str(seen + 1))
            time.sleep(float(os.environ.get("MOCK_BOX_DELAY", "0.02")))  # the restart must be newer than the mdin
            with open(rst, "w") as fh:
                fh.write(f"mock t={t0}\nbox restart {seen + 1}\n")
            with open(out_path, "w") as fh:
                fh.write("\n".join(out))
            print(BOX)
            return 1
    digest = hashlib.sha256((text + open(crd).read()).encode()).hexdigest()[:12]
    gamd_log = None
    if imin:
        out.append(" minimization done")
        if hit("MOCK_NAN_STAGE"):
            out.append(" EAMBER =  NaN ")
        with open(out_path, "w") as fh:
            fh.write("\n".join(out) + "\n")
        t1 = t0
    else:
        dt, ntpr, ig = float(kv("dt")), int(kv("ntpr")), kv("ig")
        irg, igamd = kv("irest_gamd"), kv("igamd")
        if igamd:
            nta, ntcmd, nteb = int(kv("ntave")), int(kv("ntcmd")), int(kv("nteb"))
            if irg == "1":
                if not os.path.exists("gamd-restart.dat"):
                    sys.stderr.write("ERROR: gamd-restart.dat missing\n")
                    return 3
            elif not (ntcmd % nta == 0 and nteb % nta == 0 and nst == ntcmd + nteb):
                sys.stderr.write("ERROR: ntcmd/nteb/nstlim inconsistent\n")
                return 4
        blow = hit("MOCK_BLOWUP_STAGE") or hit("MOCK_SLOW_BLOWUP_STAGE")
        low = hit("MOCK_LOW_DENSITY_STAGE")
        rnd = random.Random(int(ig) if ig and ig != "-1" else 1)
        relax = float(os.environ.get("MOCK_RELAX_NS", "0"))
        # at most ~400 output blocks, with a spacing that divides the run (so the last block is at its end)
        blocks = nst // ntpr
        step = max(1, blocks // 400)
        while step > 1 and blocks % step:
            step -= 1
        stride = ntpr * step
        for k in range(stride, nst + 1, stride):
            t = t0 + k * dt
            ramp = max(0.0, 1.0 - (t / 1000.0) / relax) * 8000.0 if relax > 0 else 0.0
            volume = "**************" if (blow and k > nst // 2) else f"{1744000 + rnd.gauss(0, 900):14.4f}"
            density = 0.515 if (blow and k > nst // 2) else (0.5 if low else 1.0351 + rnd.gauss(0, 0.0003))
            out += [
                f" NSTEP = {k:8d}   TIME(PS) = {t:10.3f}  TEMP(K) = {310 + rnd.gauss(0, 0.7):8.2f}  PRESS = {rnd.gauss(0, 50):7.1f}",
                f" Etot   = {-450000 + rnd.gauss(0, 200):14.4f}  EKtot   = 119000.0000  EPtot      = {-562500 + ramp + rnd.gauss(0, 250):14.4f}",
                f" EKCMT  = 35000.0000  VIRIAL  = 31000.0000  VOLUME     = {volume}",
                f"                                                    Density    = {density:12.4f}",
                " ---",
                "",
            ]
        if hit("MOCK_NAN_STAGE"):
            out.append(" EELEC =  NaN ")
        out += [
            " A V E R A G E S   O V E R   x   S T E P S",
            " NSTEP = 1   TIME(PS) = 0.0  TEMP(K) = 0.0  PRESS = 0.0",
            " EPtot      = 0.0",
            " VOLUME     = 0.0",
            " Density    = 0.0",
            f" digest {digest}",
        ]
        with open(out_path, "w") as fh:
            fh.write("\n".join(out) + "\n")
        t1 = t0 + nst * dt
        if hit("MOCK_SLOW_BLOWUP_STAGE"):
            time.sleep(float(os.environ.get("MOCK_SLOW_SECONDS", "20")))
        if traj:
            with open(traj, "w") as fh:
                fh.write("nc\n")
        if igamd:
            gamd_log = "# Time(ps) step Etot Edih thrT thrD dV_tot dV_dih\n1 2 3 4 5 6 7 8\n"
            with open("gamd.log", "w") as fh:
                fh.write(gamd_log)
            if irg != "1" and not os.environ.get("MOCK_NO_GAMD_RESTART"):
                with open("gamd-restart.dat", "w") as fh:
                    fh.write(f"Vmax Vmin Vavg sigmaV mock-{digest}\n")
            if irg == "1" and os.environ.get("MOCK_REWRITE_GAMD_RESTART"):
                with open("gamd-restart.dat", "w") as fh:
                    fh.write(f"rewritten {digest}\n")
    if hit("MOCK_NO_RESTART_STAGE"):
        return 0
    with open(rst, "w") as fh:
        fh.write(f"mock t={t1}\nrestart after {label} {digest}\n")
    with open(g("-inf") or "mdinfo", "w") as fh:
        fh.write("mdinfo\n")
    print(f"mock pmemd {label} done", flush=True)
    if os.environ.get("MOCK_KILL_PARENT") == label:
        os.kill(os.getppid(), signal.SIGKILL)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
