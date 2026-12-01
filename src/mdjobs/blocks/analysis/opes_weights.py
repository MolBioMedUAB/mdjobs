"""Convergence diagnostics of an OPES_METAD_EXPLORE COLVAR: opes_pipeline/helpers/analyse_colvar.py with the same maths and
output for one CV, plus --cv2 (documented by the legacy usage line, not implemented there): a 2D half-versus-half free-energy
surface. `mdjobs analyse opes colvar`."""

from __future__ import annotations

import argparse
import re

import numpy as np

DESCRIPTION = """Quick convergence diagnostics for a PLUMED OPES_METAD_EXPLORE COLVAR (column names from the #! FIELDS line).
Prints block means, round trips between --lo and --hi, the Kish effective sample size of the weights
w = exp((opes.bias - opes.rct)/kT) (whole run and halves) and the reweighted free-energy profile of the two halves, as a
convergence check. If the halves disagree or the ESS is a few per cent or less, do NOT quote the profile. With --cv2 also the
free-energy surface of both CVs for the two halves."""


def _bins(spec: str) -> np.ndarray:
    low, high, width = (float(x) for x in spec.split(":"))
    return np.arange(low, high + width / 2, width)


def main(argv=None, prog="analyse_colvar.py") -> None:
    ap = argparse.ArgumentParser(prog=prog, description=DESCRIPTION)
    ap.add_argument("colvar")
    ap.add_argument("--cv", default=None)
    ap.add_argument("--cv2", default=None, help="second CV: also print the 2D surface of both halves")
    ap.add_argument("--barrier", type=float, required=True)
    ap.add_argument("--temperature", type=float, default=310.0)
    ap.add_argument("--block-ns", type=float, default=10.0)
    ap.add_argument("--lo", type=float, default=7.0)
    ap.add_argument("--hi", type=float, default=13.0)
    ap.add_argument("--bins", default="0:16:0.5")
    ap.add_argument("--bins2", default=None, help="bins of --cv2 (default: --bins)")
    ap.add_argument("--skip-ns", type=float, default=0.0)
    a = ap.parse_args(argv)
    names = open(a.colvar).readline().split()[2:]
    d = np.loadtxt(a.colvar, comments="#")
    col = {n: i for i, n in enumerate(names)}
    for wanted in [a.cv, a.cv2, "opes.bias", "opes.rct"]:
        if wanted and wanted not in col:
            raise SystemExit(f"{a.colvar} has no column '{wanted}' (columns: {', '.join(names)})")
    cvn = a.cv or names[1]
    t = d[:, 0] / 1000
    m0 = t >= a.skip_ns
    t = t[m0]
    cv = d[m0, col[cvn]]
    bias = d[m0, col["opes.bias"]]
    rct = d[m0, col["opes.rct"]]
    kT = 0.0083144626 * a.temperature
    gamma = a.barrier / kT
    print(f"{a.colvar}: {len(t)} frames, {t[0]:.1f}-{t[-1]:.1f} ns, CV={cvn}, kT={kT:.3f}, gamma={gamma:.1f}")
    moving = [n for n in names if re.fullmatch(r"moving\d+\.bias", n)]
    if moving:
        raise SystemExit(
            f"{a.colvar} has a moving restraint ({', '.join(moving)}): a time-dependent bias cannot be reweighted this way"
        )
    static = [n for n in names if re.fullmatch(r"(wall|restraint)\d+\.bias", n)]
    lw = (bias - rct + d[m0][:, [col[n] for n in static]].sum(axis=1)) / kT if static else (bias - rct) / kT
    if static:
        print(f"weights include the static bias columns {', '.join(static)}")

    def ess(x):
        w = np.exp(x - x.max())
        return w.sum() ** 2 / (w**2).sum() / len(w)

    print("\nblock means (ns, mean CV, min, max, rct):")
    edges = np.arange(t[0], t[-1] + a.block_ns, a.block_ns)
    for lo_, hi_ in zip(edges[:-1], edges[1:], strict=True):
        s = (t >= lo_) & (t < hi_)
        if s.sum():
            print(
                f"  {lo_:7.1f}-{hi_:7.1f}  {cv[s].mean():6.2f} {cv[s].min():6.2f} {cv[s].max():6.2f}  rct={rct[s][-1]:7.2f}"
            )
    st = 0
    ev = []
    for i, x in enumerate(cv):
        s_ = -1 if x < a.lo else (1 if x > a.hi else 0)
        if s_ != 0 and s_ != st:
            if st != 0:
                ev.append(t[i])
            st = s_
    print(f"\ntransitions between CV<{a.lo} and CV>{a.hi}: {len(ev)} (~{len(ev) // 2} round trips)")
    h = len(t) // 2
    print(f"Kish ESS fraction: all {ess(lw):.4f}  first half {ess(lw[:h]):.4f}  second half {ess(lw[h:]):.4f}")
    bins = _bins(a.bins)
    cen = 0.5 * (bins[1:] + bins[:-1])

    def fes(sl):
        x = lw[sl]
        w = np.exp(x - x.max())
        hh, _ = np.histogram(cv[sl], bins=bins, weights=w)
        p = hh / hh.sum()
        with np.errstate(divide="ignore"):
            F = -kT * np.log(p)
        return F - np.nanmin(F[np.isfinite(F)])

    F1, F2 = fes(slice(0, h)), fes(slice(h, None))
    hb, _ = np.histogram(cv, bins=bins)
    print("\nCV bin   F(first half)  F(second half)  frames   [kJ/mol; inf = not visited]")
    for i in range(len(cen)):
        print(f"{cen[i]:6.2f} {F1[i]:12.1f} {F2[i]:14.1f} {hb[i]:9d}")
    if a.cv2:
        surface(cv, d[m0, col[a.cv2]], lw, kT, h, bins, _bins(a.bins2 or a.bins), cvn, a.cv2)


def surface(x, y, lw, kT, half, bins_x, bins_y, name_x, name_y) -> None:
    """Reweighted F(cv1, cv2) of both halves, one line per visited bin (kJ/mol, each half relative to its own minimum)."""

    def fes2(sl):
        w = np.exp(lw[sl] - lw[sl].max())
        hh, _, _ = np.histogram2d(x[sl], y[sl], bins=[bins_x, bins_y], weights=w)
        p = hh / hh.sum()
        with np.errstate(divide="ignore"):
            F = -kT * np.log(p)
        return F - np.nanmin(F[np.isfinite(F)])

    F1, F2 = fes2(slice(0, half)), fes2(slice(half, None))
    counts, _, _ = np.histogram2d(x, y, bins=[bins_x, bins_y])
    cen_x, cen_y = 0.5 * (bins_x[1:] + bins_x[:-1]), 0.5 * (bins_y[1:] + bins_y[:-1])
    print(f"\n2D surface of {name_x} and {name_y} (visited bins only)")
    print("CV1 bin  CV2 bin  F(first half)  F(second half)  frames   [kJ/mol; inf = not visited in that half]")
    for i, j in np.argwhere(counts > 0):
        print(f"{cen_x[i]:7.2f}  {cen_y[j]:7.2f} {F1[i, j]:14.1f} {F2[i, j]:15.1f} {int(counts[i, j]):7d}")


if __name__ == "__main__":
    main()
