"""Independent check of a ParmEd-written GROMACS topology against sander energies:
opes_pipeline/helpers/check_topology.py with the same maths and output. `mdjobs convert check-topology`.
numpy; scipy only when the topology has CMAP terms."""

from __future__ import annotations

import json
import re
import sys

LEGACY_DOC = """
Independent check of a ParmEd-written GROMACS topology against sander (no GROMACS needed).
Re-evaluates bond, angle, dihedral/improper, CMAP, 1-4 LJ and 1-4 Coulomb energies from the .top text at the coordinates
of the dry (solute-only) system and compares them with the sander single-point terms.

  python check_topology.py alox5_dry.top alox5_dry.gro sander_terms.json alox5_sol_dry.rst7
sander_terms.json: {"BOND":..,"ANGLE":..,"DIHED":..,"VDW14":..,"EEL14":..,"CMAP":..}  (kcal/mol, from a sander single point)
"""


def main(argv: list[str] | None = None, prog: str = "check_topology.py") -> None:
    import numpy as np

    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) < 3 or args[0] in ("-h", "--help"):
        print(f"usage: {prog} TOP GRO SANDER_TERMS.json [RST7]\n\n{LEGACY_DOC}")
        raise SystemExit(0 if args[:1] and args[0] in ("-h", "--help") else 2)
    top, gro, ref = args[:3]
    rst7 = args[3] if len(args) > 3 else None  # full-precision coordinates (the .gro keeps only 0.001 nm)
    KC = 4.184
    txt = open(top).read()
    mol = txt.split("[ moleculetype ]")[1]

    def section(name, s=mol):
        m = re.search(r"\[ %s \]\n(.*?)(?=\n\[ |\Z)" % name, s, re.S)
        if not m:
            return []
        out = []
        for l in m.group(1).splitlines():
            l = l.split(";")[0].strip()
            if l and not l.startswith("#"):
                out.append(l.split())
        return out

    defaults = section("defaults", txt)[0]
    fudgeLJ, fudgeQQ = float(defaults[3]), float(defaults[4])
    atomtypes = {w[0]: (float(w[-2]), float(w[-1])) for w in section("atomtypes", txt)}  # sigma, eps
    atoms = section("atoms")
    q = np.array([float(w[6]) for w in atoms])
    types = [w[1] for w in atoms]
    lines = open(gro).read().splitlines()
    n = int(lines[1])
    X = np.array(
        [[float(l[20:28]), float(l[28:36]), float(l[36:44])] for l in lines[2 : 2 + len(atoms)]]
    )  # first moleculetype only
    assert n >= len(atoms), (n, len(atoms))
    if rst7:
        rl = open(rst7).read().splitlines()
        na = int(rl[1].split()[0])
        vals = [
            float(rl[2 + i][j : j + 12])
            for i in range((na * 3 + 5) // 6)
            for j in range(0, len(rl[2 + i].rstrip()), 12)
        ]
        X = np.array(vals[: na * 3]).reshape(na, 3)[: len(atoms)] / 10.0  # A -> nm

    def dih(i, j, k, l):
        b0 = X[i] - X[j]
        b1 = X[k] - X[j]
        b2 = X[l] - X[k]
        b1n = b1 / np.linalg.norm(b1)
        v = b0 - b0.dot(b1n) * b1n
        w = b2 - b2.dot(b1n) * b1n
        return np.arctan2(np.cross(b1n, v).dot(w), v.dot(w))

    def ang(i, j, k):
        a = X[i] - X[j]
        b = X[k] - X[j]
        return np.arccos(np.clip(a.dot(b) / np.linalg.norm(a) / np.linalg.norm(b), -1, 1))

    E = {}
    E["BOND"] = sum(
        0.5 * float(w[4]) * (np.linalg.norm(X[int(w[0]) - 1] - X[int(w[1]) - 1]) - float(w[3])) ** 2
        for w in section("bonds")
        if w[2] == "1"
    )
    E["ANGLE"] = sum(
        0.5 * float(w[5]) * (ang(int(w[0]) - 1, int(w[1]) - 1, int(w[2]) - 1) - np.radians(float(w[4]))) ** 2
        for w in section("angles")
        if w[3] == "1"
    )
    ed = 0.0
    for w in section("dihedrals"):
        if w[4] in ("9", "4", "1"):
            phi = dih(*(int(x) - 1 for x in w[:4]))
            ed += float(w[6]) * (1 + np.cos(int(float(w[7])) * phi - np.radians(float(w[5]))))
        else:
            sys.exit("unexpected dihedral funct " + w[4])
    E["DIHED"] = ed
    # 1-4 pairs
    lj = qq = 0.0
    for w in section("pairs"):
        i, j = int(w[0]) - 1, int(w[1]) - 1
        r = np.linalg.norm(X[i] - X[j])
        si, ei = atomtypes[types[i]]
        sj, ej = atomtypes[types[j]]
        s_ = 0.5 * (si + sj)
        e_ = np.sqrt(ei * ej) * fudgeLJ
        lj += 4 * e_ * ((s_ / r) ** 12 - (s_ / r) ** 6)
        qq += fudgeQQ * 138.935458 * q[i] * q[j] / r
    E["VDW14"], E["EEL14"] = lj, qq
    # CMAP: key = five atom types -> grid
    cmaptypes = {}
    m = re.search(r"\[ cmaptypes \]\n(.*?)(?=\n\[ )", txt, re.S).group(1)
    for entry in m.replace("\\\n", " ").split("\n"):
        w = entry.split()
        if len(w) > 8:
            cmaptypes[tuple(w[:5])] = np.array(w[8:], float).reshape(24, 24)
    cache = {}
    ec = 0.0
    missing = 0
    for w in section("cmap"):
        a = [int(x) - 1 for x in w[:5]]
        key = tuple(types[i] for i in a)
        G = cmaptypes.get(key)
        if G is None:
            missing += 1
            continue
        if key not in cache:
            Gp = np.pad(G, 4, mode="wrap")
            ap = np.arange(-4, 28) * 15 - 180.0
            from scipy.interpolate import RectBivariateSpline  # only needed for CMAP terms

            cache[key] = RectBivariateSpline(ap, ap, Gp, kx=3, ky=3)
        ec += float(cache[key](np.degrees(dih(*a[:4])), np.degrees(dih(*a[1:])))[0, 0])
    E["CMAP"] = ec
    r = json.load(open(ref))
    print(
        f"{'term':6s} {'top (kJ)':>14s} {'sander (kJ)':>14s} {'diff (kJ)':>12s}   (sander EEL14 rescaled by the Coulomb-constant ratio {138.935458 / (332.0522173 * 4.184 / 10.0):.7f})"
    )
    ok = missing == 0
    # GROMACS uses 138.935458 kJ nm/mol/e^2 (CODATA 2018), Amber 332.0522173 kcal A/mol/e^2: a 3.5e-5 relative difference in every Coulomb term
    CONST = 138.935458 / (332.0522173 * 4.184 / 10.0)
    for k in ("BOND", "ANGLE", "DIHED", "VDW14", "EEL14", "CMAP"):
        d = E[k] - r[k] * KC * (CONST if k == "EEL14" else 1.0)
        print(f"{k:6s} {E[k]:14.3f} {r[k] * KC * (CONST if k == 'EEL14' else 1.0):14.3f} {d:12.3f}")
        ok &= abs(d) < max(0.05, 2e-4 * abs(E[k]))
    print("missing CMAP types:", missing, "| OVERALL", "PASS" if ok else "CHECK")


if __name__ == "__main__":
    main()
