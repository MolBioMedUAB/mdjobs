#!/usr/bin/env python3
"""Golden capture from the legacy helpers (CLAUDE.md §9.1).

Runs the legacy stdlib helpers on synthetic fixtures and stores their outputs in tests/golden/<tool>/<case>/ plus a MANIFEST.json
(argv, env, exit code, sha256 of every output and of every legacy script). The legacy folders are never written to:
every run happens in a temporary directory, with `python -B` and PYTHONDONTWRITEBYTECODE=1. No MD engine is involved.

  capture_golden.py --fixtures   (re)generate the synthetic inputs in tests/fixtures/legacy/ (deterministic)
  capture_golden.py --update     run every case and rewrite tests/golden/ and MANIFEST.json
  capture_golden.py              check mode: run every case and compare with what is stored (exit 1 on any difference)

tests/test_golden_integrity.py runs the check mode in pytest. gamd_reweight numbers may differ by one unit in the last digit. When a legacy script changes on purpose, re-run with --update and
review the diff: the new parity target is then a decision, recorded in docs/DEVIATIONS.md.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FIX = REPO / "tests" / "fixtures" / "legacy"
GOLD = HERE
STUBS = (
    HERE / "_stubs"
)  # a matplotlib stub that raises ImportError: the legacy reweight script then prints '[note] no PNG'

TOOLS = {
    "render_inputs": REPO / "gamd_pipeline" / "scripts" / "render_inputs.py",
    "gamd_inputs": REPO / "gamd_pipeline" / "scripts" / "gamd_inputs.py",
    "check_equil": REPO / "gamd_pipeline" / "scripts" / "check_equil.py",
    "topo_info": REPO / "gamd_pipeline" / "scripts" / "topo_info.py",
    "make_plumed": REPO / "opes_pipeline" / "make_plumed.py",
    "gamd_reweight": REPO / "gamd_pipeline" / "analysis" / "gamd_reweight.py",
}


# ============================================================================================ synthetic fixtures
def _parm7(path: Path, residues: list[tuple[str, int]]) -> None:
    natom = sum(n for _, n in residues)
    ptr, first = [], 1
    for _, n in residues:
        ptr.append(first)
        first += n
    pointers = [0] * 31
    pointers[0], pointers[11] = natom, len(residues)

    def ints(vals):
        return "".join("".join(f"{v:8d}" for v in vals[i : i + 10]) + "\n" for i in range(0, len(vals), 10))

    labels = "".join(f"{name:<4s}" for name, _ in residues)
    lab_lines = "".join(labels[i : i + 80] + "\n" for i in range(0, len(labels), 80))
    path.write_text(
        "%VERSION  VERSION_STAMP = V0001.000  DATE = 01/01/00  00:00:00\n%FLAG TITLE\n%FORMAT(20a4)\nmini\n"
        "%FLAG POINTERS\n%FORMAT(10I8)\n"
        + ints(pointers)
        + "%FLAG RESIDUE_LABEL\n%FORMAT(20a4)\n"
        + lab_lines
        + "%FLAG RESIDUE_POINTER\n%FORMAT(10I8)\n"
        + ints(ptr)
    )


def _pmemd_out(path: Path, rows: list[tuple[float, float, float, float, float]], nstep0: int = 0) -> None:
    out = [" mock pmemd output (synthetic fixture)\n", "\n   4.  RESULTS\n\n"]
    for i, (t, temp, ep, vol, dens) in enumerate(rows):  # noqa: B007
        out.append(
            f" NSTEP = {nstep0 + (i + 1) * 500:8d}   TIME(PS) = {t:10.3f}  TEMP(K) = {temp:8.2f}  PRESS =     0.0\n"
        )
        out.append(f" Etot   = {ep + 12000:14.4f}  EKtot   = 12000.0000  EPtot      = {ep:14.4f}\n")
        out.append(" BOND   =      1000.0000  ANGLE   =      2000.0000  DIHED      =      3000.0000\n")
        out.append(f" EKCMT  =      5000.0000  VIRIAL  =      5000.0000  VOLUME     = {vol:14.4f}\n")
        out.append(f"                                                    Density    = {dens:14.4f}\n")
        out.append(" ------------------------------------------------------------------------------\n\n")
    out.append("      A V E R A G E S   O V E R     1000 S T E P S\n\n")
    out.append(
        " NSTEP =     1000   TIME(PS) =       0.000  TEMP(K) =     1.00  PRESS =     0.0\n EPtot      =         1.0000\n"
    )
    path.write_text("".join(out))


def _series(n: int, seed: int, *, drift_ep: float = 0.0, temp: float = 310.0, window_from: int = 25):
    rnd = random.Random(seed)
    rows = []
    for i in range(n):
        ramp = drift_ep * max(0, i - window_from) / max(1, n - window_from)
        rows.append(
            (
                (i + 1) * 1000.0,
                temp + rnd.gauss(0, 0.3),
                -52000.0 * (1 + ramp) + rnd.gauss(0, 15),
                300000.0 + rnd.gauss(0, 120),
                1.010 + rnd.gauss(0, 0.0008),
            )
        )
    return rows


def _write_series(d: Path, rows, split: int | None = None) -> None:
    d.mkdir(parents=True, exist_ok=True)
    split = split or len(rows) // 2
    first, second = rows[:split], rows[split:]
    _pmemd_out(d / "07_Prod_001.out", first)
    # the time axis restarts in the second file (legacy offsets it so the series stays continuous)
    restarted = [(t - first[-1][0], *r) for t, *r in second]
    _pmemd_out(d / "07_Prod_002.out", restarted, nstep0=len(first) * 500)


def _gro(path: Path) -> None:
    lines, idx = [], 0

    def add(resnr, resname, atom, x):
        nonlocal idx
        idx += 1
        lines.append(f"{resnr % 100000:5d}{resname:<5s}{atom:>5s}{idx % 100000:5d}{x[0]:8.3f}{x[1]:8.3f}{x[2]:8.3f}")

    names = {160: "ASH", 175: "GLY", 180: "HIE", 185: "CYX", 190: "GLY", 200: "LYN"}
    for r in range(150, 216):
        rn = names.get(r, "ALA")
        base = 0.15 * (r - 150)
        atoms = ["N", "CA", "C", "O", "H"] + ([] if rn == "GLY" else ["CB"]) + (["HA2", "HA3"] if rn == "GLY" else [])
        for k, a in enumerate(atoms):
            add(r, rn, a, (base + 0.01 * k, 1.0 + 0.02 * (r % 7), 2.0 + 0.015 * k))
    add(216, "FE1", "FE1", (3.0, 3.0, 3.0))
    for w in range(217, 220):
        for k, a in enumerate(["OW", "HW1", "HW2"]):
            add(w, "WT1", a, (3.5 + 0.1 * (w - 217), 3.0 + 0.01 * k, 3.0))
    path.write_text("synthetic fixture\n" + f"{idx:5d}\n" + "\n".join(lines) + "\n   6.00000   6.00000   6.00000\n")


def _gamd_logs(d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(777)
    n_per, total = 400, 0
    for f in (1, 2):
        rows = ["#Time-step(ps)  Total-Nsteps Pot-Energy Dih-Energy ... (synthetic fixture)\n"] if f == 1 else []
        rows.append(
            "# ntwx  total_nstep  Total-Energy  Potential-Energy  Kinetic-Energy  Dihedral-Energy  Boost-Energy-Potential  Boost-Energy-Dihedral\n"
        )
        for _ in range(n_per):
            total += 5000
            bp, bd = max(0.0, rnd.gauss(18, 4)), max(0.0, rnd.gauss(6, 2))
            rows.append(
                f"{50:6d} {total:10d} {-40000 + rnd.gauss(0, 30):12.4f} {-52000 + rnd.gauss(0, 30):12.4f} {12000 + rnd.gauss(0, 20):10.4f} "
                f"{3000 + rnd.gauss(0, 10):10.4f} {bp:10.4f} {bd:10.4f}\n"
            )
        (d / f"10_GaMD_Prod_{f:03d}.gamd.log").write_text("".join(rows))
    for name, phase, amp in (("cv.dat", 0.0, 2.0), ("cv2.dat", 1.0, 1.5)):
        rnd2 = random.Random(11 if name == "cv.dat" else 12)
        rows = ["#Frame    value\n"] + [
            f"{i + 1:8d} {3 + amp * math.sin(i / 60.0 + phase) + rnd2.gauss(0, 0.3):10.4f}\n" for i in range(2 * n_per)
        ]
        (d / name).write_text("".join(rows))
    short = (d / "cv.dat").read_text().splitlines(keepends=True)[:-5]
    (d / "cv_short.dat").write_text("".join(short))


def make_fixtures() -> None:
    if FIX.exists():
        shutil.rmtree(FIX)
    FIX.mkdir(parents=True)
    res = [
        ("ALA", 5),
        ("GLY", 4),
        ("SER", 6),
        ("HIE", 7),
        ("LEU", 8),
        ("VAL", 7),
        ("FE1", 1),
        ("CA", 1),
        ("WAT", 3),
        ("WAT", 3),
        ("Na+", 1),
        ("Cl-", 1),
    ]
    _parm7(FIX / "mini.parm7", res)
    _parm7(FIX / "interleaved.parm7", res[:8] + [("WAT", 3)] + [("ALA", 5)] + res[9:])
    _parm7(FIX / "nosolvent.parm7", res[:8])
    _write_series(FIX / "equil_pass", _series(100, 1))
    _write_series(FIX / "equil_fail", _series(100, 2, drift_ep=0.004))
    _write_series(FIX / "equil_temp", _series(100, 3, temp=312.5))
    _write_series(FIX / "equil_short", _series(40, 4))
    tsv = ["# t_ps temp eptot volume density\n"] + [" ".join(f"{v:.6g}" for v in r) + "\n" for r in _series(100, 1)]
    (FIX / "series.tsv").write_text("".join(tsv))
    _gro(FIX / "mini.gro")
    _gamd_logs(FIX / "gamd")


# ============================================================================================ cases
@dataclass
class Step:
    tool: str
    args: list[str]
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class Case:
    tool: str
    name: str
    args: list[str]
    env: dict[str, str] = field(default_factory=dict)
    copy: dict[str, str] = field(
        default_factory=dict
    )  # fixture (relative to FIX) -> name in the work dir ('.' = its content)
    pre: list[Step] = field(default_factory=list)  # legacy steps that prepare input (not captured)
    collect: list[str] = field(default_factory=list)  # globs of output files to store

    @property
    def key(self) -> str:
        return f"{self.tool}/{self.name}"


RENDER_ENV = {
    "SYSTEM": "solution",
    "PROT_RES": "1-672",
    "HET_RES": "673-677",
    "NSOLUTE": "34000",
    "TEMP": "310",
    "CUT": "10",
    "BAROSTAT": "berendsen",
    "PROD_NS": "250",
    "TRAJ_PS": "100",
}


def render_env(**kw) -> dict[str, str]:
    return {**RENDER_ENV, **kw}


def _cases() -> list[Case]:
    cs: list[Case] = []
    # ---- render_inputs: both system types, both barostats, het residues on/off, and the error paths
    for sysname in ("solution", "membrane"):
        for baro in ("berendsen", "mc"):
            cs.append(
                Case(
                    "render_inputs",
                    f"{sysname}_{baro}",
                    ["inputs"],
                    render_env(SYSTEM=sysname, BAROSTAT=baro),
                    collect=["inputs/*"],
                )
            )
    cs.append(
        Case(
            "render_inputs",
            "solution_no_het_other_temp",
            ["inputs"],
            render_env(HET_RES="none", TEMP="300", CUT="9", PROD_NS="1", TRAJ_PS="25"),
            collect=["inputs/*"],
        )
    )
    cs.append(
        Case("render_inputs", "error_missing_env", ["inputs"], {k: v for k, v in RENDER_ENV.items() if k != "NSOLUTE"})
    )
    cs.append(Case("render_inputs", "error_bad_range", ["inputs"], render_env(PROT_RES="1-x")))
    cs.append(Case("render_inputs", "error_bad_barostat", ["inputs"], render_env(BAROSTAT="langevin")))
    # ---- gamd_inputs: derived from a rendered 07_Prod.in
    pre = lambda **kw: [Step("render_inputs", ["inputs"], render_env(**kw))]  # noqa: E731
    base = ["--like", "inputs/07_Prod.in", "--parm", "mini.parm7", "--outdir", "gamd"]
    cp = {"mini.parm7": "mini.parm7"}
    cs += [
        Case(
            "gamd_inputs",
            "solution_nvt_dual",
            base + ["--mode", "dual", "--ensemble", "nvt"],
            copy=cp,
            pre=pre(),
            collect=["gamd/*"],
        ),
        Case("gamd_inputs", "solution_npt_dual_default_ensemble", base, copy=cp, pre=pre(), collect=["gamd/*"]),
        Case(
            "gamd_inputs",
            "membrane_npt_dual",
            base + ["--mode", "dual", "--ensemble", "npt"],
            copy=cp,
            pre=pre(SYSTEM="membrane"),
            collect=["gamd/*"],
        ),
        Case(
            "gamd_inputs",
            "membrane_nvt_dual",
            base + ["--ensemble", "nvt"],
            copy=cp,
            pre=pre(SYSTEM="membrane"),
            collect=["gamd/*"],
        ),
        Case(
            "gamd_inputs",
            "solution_nvt_tot_sigma5",
            base + ["--mode", "tot", "--sigma0P", "5.0", "--ensemble", "nvt"],
            copy=cp,
            pre=pre(),
            collect=["gamd/*"],
        ),
        Case(
            "gamd_inputs",
            "solution_nvt_dih_windows",
            base
            + [
                "--mode",
                "dih",
                "--sigma0D",
                "4.0",
                "--iE",
                "2",
                "--cmd-aves",
                "5",
                "--eb-aves",
                "5",
                "--prep-aves",
                "1",
                "--ensemble",
                "nvt",
            ],
            copy=cp,
            pre=pre(),
            collect=["gamd/*"],
        ),
        Case(
            "gamd_inputs",
            "solution_nvt_dualnb_ntave1000_names",
            base
            + [
                "--mode",
                "dualnb",
                "--ntave",
                "1000",
                "--ensemble",
                "nvt",
                "--traj-ps",
                "50",
                "--equil-name",
                "09_E",
                "--prod-name",
                "10_P",
            ],
            copy=cp,
            pre=pre(),
            collect=["gamd/*"],
        ),
        Case(
            "gamd_inputs",
            "warn_monte_carlo_barostat",
            base + ["--ensemble", "npt"],
            copy=cp,
            pre=pre(BAROSTAT="mc"),
            collect=["gamd/*"],
        ),
        Case(
            "gamd_inputs",
            "error_dt_too_long",
            base,
            copy=cp,
            pre=pre() + [Step("__sed__", ["inputs/07_Prod.in", "dt=0.002", "dt=0.004"])],
        ),
    ]
    # ---- check_equil: PASS, FAIL (drift), FAIL (temperature), not evaluable, empty block, tsv in/out, --end-ns
    ce = [
        "--glob",
        "equil/07_Prod_*.out",
        "--window-ns",
        "75",
        "--blocks",
        "6",
        "--temp",
        "310",
        "--out",
        "equil_check.txt",
        "--tsv-out",
        "series.tsv",
    ]
    for name, d in (
        ("pass", "equil_pass"),
        ("fail_drift", "equil_fail"),
        ("fail_temperature", "equil_temp"),
        ("not_evaluable_short", "equil_short"),
    ):
        cs.append(Case("check_equil", name, ce, copy={d: "equil"}, collect=["equil_check.txt", "series.tsv"]))
    cs.append(
        Case(
            "check_equil",
            "not_evaluable_empty_block",
            ["--glob", "equil/07_Prod_*.out", "--blocks", "80"],
            copy={"equil_pass": "equil"},
        )
    )
    cs.append(
        Case(
            "check_equil",
            "pass_from_tsv_end_ns",
            ["--tsv", "series.tsv", "--window-ns", "60", "--blocks", "5", "--end-ns", "90", "--out", "r.txt"],
            copy={"series.tsv": "series.tsv"},
            collect=["r.txt"],
        )
    )
    cs.append(Case("check_equil", "error_no_files", ["--glob", "nothing_*.out"]))
    # ---- topo_info
    for name, parm, args in (
        ("summary", "mini.parm7", []),
        ("nsolute", "mini.parm7", ["--nsolute"]),
        ("check_ok", "mini.parm7", ["--check", "1-6", "7-8"]),
        ("check_het_none", "mini.parm7", ["--check", "1-6", "none"]),
        ("check_outside_solute", "mini.parm7", ["--check", "1-12", "none"]),
        ("nsolute_interleaved_solvent", "interleaved.parm7", ["--nsolute"]),
        ("summary_interleaved_solvent", "interleaved.parm7", []),
        ("nsolute_no_solvent", "nosolvent.parm7", ["--nsolute"]),
    ):
        cs.append(Case("topo_info", name, [parm] + args, copy={parm: parm}))
    # ---- make_plumed (OPES helix preset): 1D, 2D, monitors, windows, --monitor, --restart, variants
    mp = ["--gro", "mini.gro", "--outdir", "out"]
    pre_out = [Step("__mkdir__", ["out"])]
    gro = {"mini.gro": "mini.gro"}
    mpc = lambda name, extra: cs.append(Case("make_plumed", name, mp + extra, copy=gro, pre=pre_out, collect=["out/*"]))  # noqa: E731
    mpc("1d_default", [])
    mpc(
        "1d_barrier_temperature_strides",
        ["--barrier", "100", "--temperature", "310", "--state-stride", "5000", "--pace", "500"],
    )
    mpc(
        "1d_monitor_ranges",
        ["--monitor-ranges", "172-198 176-189 191-198", "--barrier", "100", "--state-stride", "5000"],
    )
    mpc(
        "2d",
        [
            "--first",
            "172",
            "--last",
            "180",
            "--first2",
            "185",
            "--last2",
            "193",
            "--barrier",
            "100",
            "--state-stride",
            "5000",
        ],
    )
    mpc(
        "2d_with_monitors_and_windows",
        [
            "--first",
            "172",
            "--last",
            "180",
            "--first2",
            "185",
            "--last2",
            "193",
            "--monitor-ranges",
            "172-198",
            "--monitor-windows",
            "172-198",
            "--barrier",
            "100",
        ],
    )
    mpc("windows_only", ["--monitor-windows", "172-198"])
    mpc(
        "unbiased_monitor",
        ["--monitor", "--state-stride", "5000", "--monitor-ranges", "172-198 176-189", "--monitor-windows", "172-198"],
    )
    mpc("restart", ["--restart", "--barrier", "100", "--state-stride", "5000"])
    mpc("variant_ha2_helix", ["--gly", "HA2", "--cvarg", "helix", "--barrier", "100"])
    mpc(
        "variant_ha1_lessthan_2d_restart",
        [
            "--gly",
            "HA1",
            "--cvarg",
            "helix.lessthan",
            "--first2",
            "185",
            "--last2",
            "193",
            "--restart",
            "--flush",
            "1000",
        ],
    )
    mpc(
        "ee_range_and_r0",
        ["--ee-first", "175", "--ee-last", "195", "--r0", "0.1", "--sigma-min", "0.2", "--colvar-stride", "250"],
    )
    cs.append(
        Case(
            "make_plumed",
            "error_no_fe1_residue",
            ["--gro", "nofe.gro", "--outdir", "out"],
            copy={},
            pre=pre_out + [Step("__nofe__", [])],
        )
    )
    # ---- gamd_reweight: prep and pmf (matplotlib is stubbed out so no PNG is written)
    logs = ["--logs", "gamd/10_GaMD_Prod_*.gamd.log", "--temp", "310"]
    gl = {"gamd": "gamd"}
    prep_step = Step("gamd_reweight", ["prep"] + logs + ["--out", "weights.dat"])
    cs.append(
        Case("gamd_reweight", "prep", ["prep"] + logs + ["--out", "weights.dat"], copy=gl, collect=["weights.dat"])
    )
    cs.append(
        Case(
            "gamd_reweight",
            "prep_skip_cols",
            ["prep"] + logs + ["--out", "w.dat", "--skip", "10", "--cols", "7"],
            copy=gl,
            collect=["w.dat"],
        )
    )
    cs.append(Case("gamd_reweight", "error_prep_no_files", ["prep", "--logs", "nothing*.log", "--temp", "310"]))
    pm = [
        "pmf",
        "--weights",
        "weights.dat",
        "--cv",
        "gamd/cv.dat",
        "--cvcol",
        "2",
        "--temp",
        "310",
        "--bins",
        "20",
        "--cutoff",
        "5",
        "--out",
        "pmf",
    ]
    for name, extra in (
        ("pmf_cumulant", []),
        ("pmf_exp", ["--method", "exp"]),
        ("pmf_none", ["--method", "none"]),
        ("pmf_range_blocks", ["--range", "1", "5", "--blocks", "2", "--emax", "8"]),
        ("pmf_2d_cumulant", ["--cv2", "gamd/cv2.dat", "--cvcol2", "2", "--bins", "8", "--cutoff", "3"]),
    ):
        cs.append(Case("gamd_reweight", name, pm + extra, copy=gl, pre=[prep_step], collect=["pmf_pmf.dat"]))
    cs.append(
        Case(
            "gamd_reweight", "error_pmf_row_mismatch", pm[:3] + ["gamd/cv_short.dat"] + pm[4:], copy=gl, pre=[prep_step]
        )
    )
    return cs


# ============================================================================================ execution
def _env(extra: dict[str, str], tool: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "LC_ALL": "C",
        "LANG": "C",
    }
    if tool == "gamd_reweight":
        env["PYTHONPATH"] = str(STUBS)
    env.update(extra)
    return env


def _run(step: Step, cwd: Path) -> subprocess.CompletedProcess:
    if step.tool == "__mkdir__":
        (cwd / step.args[0]).mkdir(exist_ok=True)
        return subprocess.CompletedProcess([], 0, "", "")
    if step.tool == "__sed__":
        p = cwd / step.args[0]
        p.write_text(p.read_text().replace(step.args[1], step.args[2]))
        return subprocess.CompletedProcess([], 0, "", "")
    if step.tool == "__nofe__":
        txt = (FIX / "mini.gro").read_text().replace("FE1", "XXX")
        (cwd / "nofe.gro").write_text(txt)
        return subprocess.CompletedProcess([], 0, "", "")
    argv = [sys.executable, "-B", str(TOOLS[step.tool])] + step.args
    return subprocess.run(argv, cwd=cwd, env=_env(step.env, step.tool), capture_output=True, text=True)


_TRACE_FILE = re.compile(r'^\s*File ".*", line \d+')
_WARNING = re.compile(r"^.*?:\d+: (\w*Warning: .*)$")


def portable_stderr(text: str) -> str:
    """stderr without what depends on where and with which Python/numpy the capture ran: a traceback is reduced to its last
    line (the exception), a warning to "Category: message". Script messages are kept as they are."""
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("Traceback (most recent call last):"):
            i += 1
            while i < len(lines) and (lines[i].startswith(" ") or _TRACE_FILE.match(lines[i])):
                i += 1
            if i < len(lines):
                out.append(lines[i])
        elif _WARNING.match(line):
            out.append(_WARNING.match(line).group(1))
            if i + 1 < len(lines) and lines[i + 1].startswith("  "):
                i += 1  # the quoted source line of the warning
        else:
            out.append(line)
        i += 1
    return "".join(f"{x}\n" for x in out)


def run_case(case: Case) -> dict:
    with tempfile.TemporaryDirectory(prefix="golden-") as tmp:
        cwd = Path(tmp)
        for src, dst in case.copy.items():
            s = FIX / src
            if s.is_dir():
                shutil.copytree(s, cwd / dst)
            else:
                shutil.copyfile(s, cwd / dst)
        for st in case.pre:
            r = _run(st, cwd)
            if r.returncode != 0:
                raise RuntimeError(f"{case.key}: preparation step {st.tool} {st.args} failed: {r.stderr}")
        r = _run(Step(case.tool, case.args, case.env), cwd)
        files = {}
        for pat in case.collect:
            for p in sorted(cwd.glob(pat)):
                if p.is_file():
                    files[p.relative_to(cwd).as_posix()] = p.read_bytes()
        return {"exit": r.returncode, "stdout": r.stdout, "stderr": portable_stderr(r.stderr), "files": files}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def manifest_for(results: dict[str, dict], cases: list[Case]) -> dict:
    import numpy

    return {
        "note": "Golden outputs of the legacy helpers (CLAUDE.md §9.1). Regenerate with tests/golden/capture_golden.py --update.",
        "numpy": numpy.__version__,
        "legacy_sha256": {t: sha(p.read_bytes()) for t, p in sorted(TOOLS.items())},
        "cases": {
            c.key: {
                "argv": [Path(TOOLS[c.tool]).name] + c.args,
                "env": c.env,
                "exit": results[c.key]["exit"],
                "files": {k: sha(v) for k, v in results[c.key]["files"].items()},
            }
            for c in cases
        },
    }


def write_golden(case: Case, res: dict) -> None:
    d = GOLD / case.tool / case.name
    if d.exists():
        shutil.rmtree(d)
    (d / "files").mkdir(parents=True)
    (d / "stdout.txt").write_text(res["stdout"])
    (d / "stderr.txt").write_text(res["stderr"])
    (d / "exit_code.txt").write_text(f"{res['exit']}\n")
    for rel, data in res["files"].items():
        t = d / "files" / rel
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_bytes(data)


# Tools whose printed floating-point numbers may differ by one unit in the last digit (another numpy/BLAS build).
# Every other tool is compared byte for byte. User decision, 2026-11-30.
TOLERANT_TOOLS = {"gamd_reweight"}
_NUMBER = re.compile(r"(-?\d+(?:\.\d+)?)")


def close_text(golden: str, new: str) -> bool:
    """Equal, except that a decimal number may differ by at most one unit in its last printed digit.
    Text, integers, line structure and the number of printed decimals must be identical."""
    if golden == new:
        return True
    a, b = _NUMBER.split(golden), _NUMBER.split(new)
    if len(a) != len(b):
        return False
    for i, (x, y) in enumerate(zip(a, b, strict=True)):
        if x == y:
            continue
        if i % 2 == 0 or "." not in x or "." not in y:  # text between numbers, or an integer
            return False
        decimals = len(x.split(".")[1])
        if len(y.split(".")[1]) != decimals or abs(float(x) - float(y)) > 1.01 * 10**-decimals:
            return False
    return True


def same(tool: str, golden: bytes, new: bytes) -> bool:
    if golden == new:
        return True
    return tool in TOLERANT_TOOLS and close_text(golden.decode(), new.decode())


def compare(case: Case, res: dict) -> list[str]:
    d = GOLD / case.tool / case.name
    if not d.exists():
        return [f"{case.key}: no golden directory (run with --update)"]
    bad = []
    if not same(case.tool, (d / "stdout.txt").read_bytes(), res["stdout"].encode()):
        bad.append(f"{case.key}: stdout differs")
    if not same(case.tool, (d / "stderr.txt").read_bytes(), res["stderr"].encode()):
        bad.append(f"{case.key}: stderr differs")
    if int((d / "exit_code.txt").read_text()) != res["exit"]:
        bad.append(f"{case.key}: exit code {res['exit']} != golden {(d / 'exit_code.txt').read_text().strip()}")
    stored = {
        p.relative_to(d / "files").as_posix(): p.read_bytes() for p in sorted((d / "files").rglob("*")) if p.is_file()
    }
    if set(stored) != set(res["files"]):
        bad.append(f"{case.key}: file set differs: {sorted(set(stored) ^ set(res['files']))}")
    for rel in set(stored) & set(res["files"]):
        if not same(case.tool, stored[rel], res["files"][rel]):
            bad.append(f"{case.key}: {rel} differs")
    return bad


def main(argv: list[str]) -> int:
    if "--fixtures" in argv:
        make_fixtures()
        print(f"fixtures written to {FIX}")
        return 0
    update = "--update" in argv
    cases = _cases()
    results = {c.key: run_case(c) for c in cases}
    if update:
        for c in cases:
            write_golden(c, results[c.key])
        (GOLD / "MANIFEST.json").write_text(json.dumps(manifest_for(results, cases), indent=1, sort_keys=True) + "\n")
        print(f"wrote {len(cases)} golden cases and MANIFEST.json")
        return 0
    problems = [m for c in cases for m in compare(c, results[c.key])]
    man = json.loads((GOLD / "MANIFEST.json").read_text())
    for t, p in TOOLS.items():
        if man["legacy_sha256"].get(t) != sha(p.read_bytes()):
            problems.append(f"legacy script {t} changed since the golden capture (sha256 differs)")
    for p in problems:
        print(p)
    print("golden check:", "FAILED" if problems else f"OK ({len(cases)} cases)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
