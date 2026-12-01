"""GaMD reweighting for Amber gamd.log files: gamd_pipeline/analysis/gamd_reweight.py, with the same maths, arguments
and output files (golden cases tests/golden/gamd_reweight). `mdjobs analyse gamd reweight-prep|reweight-pmf`."""

import argparse
import glob
import sys

import numpy as np

LEGACY_DOC = """GaMD reweighting for Amber gamd.log files (numpy only; matplotlib optional for the PNG).

Two sub-commands.

 1) prep   gamd.log file(s)  ->  weights.dat   (the format of the Miao-lab PyReweighting tools)
      weights.dat columns: dV/kT | step | dV in kcal/mol,  with dV = column 7 + column 8 of gamd.log
      (Amber 14+ layout as documented by the GaMD authors: 7 = total-potential boost, 8 = dihedral boost; the other is 0 in single-boost runs).
      Prints sigma(dV) per file and overall: the cumulant (Gaussian) reweighting is reliable only if sigma(dV) is small
      (GaMD target sigma0 = 6 kcal/mol per boost; the PyReweighting authors quote <= ~9 kcal/mol for large systems).
      Use only PRODUCTION logs (10_GaMD_Prod_*.gamd.log); 09_GaMD_Equil.gamd.log contains the cMD and equilibration part, do not reweight it.

      gamd_reweight.py prep --logs rep1/10_GaMD_Prod_*.gamd.log --temp 310 --out rep1_weights.dat

 2) pmf    weights.dat + one or two CV time series -> free-energy profile / surface
      The CV file(s) must hold ONE ROW PER gamd.log ROW, i.e. one per trajectory frame (gamd.log is flushed every ntwx steps, the same
      interval as the trajectory): run cpptraj on the same 10_GaMD_Prod_*.nc files in the same order. cpptraj .dat files have a '#Frame' header
      and the frame number in column 1, so the CV is normally column 2 (--cvcol 2).
      Methods:  cumulant (default, 2nd-order cumulant expansion = 'Gaussian approximation', as PyReweighting amdweight_CE)
                exp      (direct exponential average, exact but dominated by few frames when dV is large; prints the Kish effective sample size)
                none     (unreweighted histogram of the boosted run)
      --blocks B splits the series into B contiguous blocks and prints the PMF spread between them (a convergence indicator, not an error bar
      of the model).  Bins with fewer than --cutoff frames are dropped; PMF values above --emax are capped.

      gamd_reweight.py pmf --weights rep1_weights.dat --cv rep1_helix.dat --cvcol 2 --bins 60 --cutoff 10 --emax 12 --temp 310 --blocks 4 --out rep1_helix
      gamd_reweight.py pmf --weights rep1_weights.dat --cv rep1_rg.dat --cvcol 2 --cv2 rep1_d.dat --cvcol2 2 --bins 50 --out rep1_rg_d

 Several replicas: run prep/pmf per replica first and compare; pooled data from replicas with different boost parameters is only a rough check.
"""

KB = 0.0019872036  # kcal/mol/K


def read_log(path, cols):
    rows, hdr = [], []
    for line in open(path):
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            hdr.append(s)
            continue
        p = s.split()
        try:
            v = [float(x) for x in p]
        except ValueError:
            hdr.append(s)
            continue
        if len(v) >= max(cols):
            rows.append(v)
    return np.array(rows), hdr


def prep(a):
    files = sorted(sum([glob.glob(f) for f in a.logs], []))
    assert files, "no gamd.log files found"
    kT = KB * a.temp
    allrows = []
    off = 0.0
    for f in files:
        d, hdr = read_log(f, a.cols)
        if len(d) == 0:
            sys.exit(f"{f}: no numeric rows with {max(a.cols)} columns (header: {hdr[:2]})")
        dv = sum(d[:, c - 1] for c in a.cols)
        step = d[:, 1] + off
        off = step[-1]
        print(
            f"{f}: {len(d)} rows, dV mean {dv.mean():.2f} sd {dv.std():.2f} max {dv.max():.2f} kcal/mol"
            + (f"   header: {hdr[0][:100]}" if hdr else "")
        )
        allrows.append(np.column_stack([dv / kT, step, dv]))
    w = np.vstack(allrows)
    if a.skip:
        w = w[a.skip :]
    np.savetxt(a.out, w, fmt="%.6f %d %.6f")
    dv = w[:, 2]
    wt = np.exp((dv - dv.max()) / kT)
    ess = wt.sum() ** 2 / (wt**2).sum()
    print(
        f"wrote {a.out}: {len(w)} frames; dV mean {dv.mean():.2f}, sd {dv.std():.2f}, max {dv.max():.2f} kcal/mol; Kish ESS of exp(dV/kT) = {ess:.0f} ({100 * ess / len(dv):.1f}% of frames)"
    )
    print(
        "check: sd(dV) should be close to / below sigma0 (6 kcal/mol default); a much larger value means the cumulant PMF is unreliable."
    )


def read_col(path, col):
    return np.array([float(l.split()[col - 1]) for l in open(path) if l.strip() and not l.lstrip().startswith("#")])


def hist_pmf(xs, dv, kT, edges, cutoff, emax, method):
    """xs: list of arrays (1 or 2 CVs). returns PMF array shaped like the bin grid (nan where < cutoff frames)."""
    shape = [len(e) - 1 for e in edges]
    ids = []
    for x, e in zip(xs, edges):
        ids.append(np.clip(np.digitize(x, e) - 1, 0, len(e) - 2))
    flat = np.ravel_multi_index(ids, shape)
    nb = int(np.prod(shape))
    n = np.bincount(flat, minlength=nb).astype(float)
    ok = n >= cutoff
    if method == "none":
        lp = np.log(np.where(n > 0, n, np.nan))
    elif method == "cumulant":
        s1 = np.bincount(flat, weights=dv, minlength=nb)
        s2 = np.bincount(flat, weights=dv**2, minlength=nb)
        m = np.where(n > 0, s1 / np.maximum(n, 1), 0.0)
        var = np.where(n > 0, s2 / np.maximum(n, 1) - m**2, 0.0)
        lp = np.log(np.where(n > 0, n, np.nan)) + m / kT + 0.5 * np.maximum(var, 0) / kT**2
    elif method == "exp":
        w = np.exp((dv - dv.max()) / kT)
        lp = np.log(np.where(n > 0, np.bincount(flat, weights=w, minlength=nb), np.nan))
    else:
        raise ValueError(method)
    lp = np.where(ok, lp, np.nan)
    pmf = -kT * (lp - np.nanmax(lp))
    pmf -= np.nanmin(pmf)
    pmf = np.where(pmf > emax, emax, pmf)
    return pmf.reshape(shape), n.reshape(shape)


def pmf(a):
    kT = KB * a.temp
    w = np.loadtxt(a.weights)
    dv = w[:, 2]
    if abs(np.median(w[:, 0] * kT - dv)) > 1e-3 * max(1.0, abs(dv).max()):
        print(
            "[warn] column 1 * kT differs from column 3: the weights file was made at another temperature than --temp",
            file=sys.stderr,
        )
    xs = [read_col(a.cv, a.cvcol)] + ([read_col(a.cv2, a.cvcol2)] if a.cv2 else [])
    for x in xs:
        if len(x) != len(dv):
            sys.exit(
                f"row mismatch: {len(dv)} weights vs {len(x)} CV values. One CV row per gamd.log row is required (same files, same order, same stride; check that prep did not --skip rows the CV file still has)."
            )
    lo = [x.min() for x in xs]
    hi = [x.max() for x in xs]
    if a.range:
        r = a.range
        lo[0], hi[0] = r[0], r[1]
    if a.range2 and a.cv2:
        lo[1], hi[1] = a.range2
    edges = [np.linspace(l, h, a.bins + 1) for l, h in zip(lo, hi)]
    P, N = hist_pmf(xs, dv, kT, edges, a.cutoff, a.emax, a.method)
    cen = [0.5 * (e[1:] + e[:-1]) for e in edges]
    print(
        f"{len(dv)} frames, method {a.method}, T {a.temp} K, bins with >= {a.cutoff} frames: {int(np.isfinite(P).sum())}/{P.size}; sd(dV) {dv.std():.2f} kcal/mol"
    )
    if a.method == "exp":
        wt = np.exp((dv - dv.max()) / kT)
        print(f"Kish ESS {wt.sum() ** 2 / (wt**2).sum():.0f} frames")
    if a.blocks and a.blocks > 1:
        pb = []
        for idx in np.array_split(np.arange(len(dv)), a.blocks):
            pb.append(
                hist_pmf([x[idx] for x in xs], dv[idx], kT, edges, max(1, a.cutoff // a.blocks), a.emax, a.method)[0]
            )
        pb = np.array(pb)
        sd = np.nanstd(pb, axis=0)
        ok = np.isfinite(sd) & np.isfinite(P) & (P < a.emax)
        print(
            f"block spread ({a.blocks} blocks): mean sd {np.nanmean(sd[ok]):.2f}, max {np.nanmax(sd[ok]):.2f} kcal/mol over {int(ok.sum())} populated bins"
            if ok.any()
            else "block spread: no bin populated in all blocks"
        )
    if len(xs) == 1:
        out = np.column_stack([cen[0], P, N])
        np.savetxt(a.out + "_pmf.dat", out, fmt="%.5f", header="cv pmf(kcal/mol) frames")
    else:
        X, Y = np.meshgrid(cen[0], cen[1], indexing="ij")
        np.savetxt(
            a.out + "_pmf.dat",
            np.column_stack([X.ravel(), Y.ravel(), P.ravel(), N.ravel()]),
            fmt="%.5f",
            header="cv1 cv2 pmf(kcal/mol) frames",
        )
    print(f"wrote {a.out}_pmf.dat")
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(4.2, 3.4))
        if len(xs) == 1:
            ax.plot(cen[0], P, "-")
            ax.set_xlabel(a.label or "CV")
            ax.set_ylabel("PMF (kcal/mol)")
        else:
            im = ax.pcolormesh(edges[0], edges[1], np.ma.masked_invalid(P).T, cmap="viridis_r")
            fig.colorbar(im, label="PMF (kcal/mol)")
            ax.set_xlabel(a.label or "CV1")
            ax.set_ylabel(a.label2 or "CV2")
        fig.tight_layout()
        fig.savefig(a.out + "_pmf.png", dpi=200)
        print(f"wrote {a.out}_pmf.png")
    except Exception as e:
        print("[note] no PNG:", e)


def main(argv=None, prog="gamd_reweight.py"):
    ap = argparse.ArgumentParser(
        prog=prog, description=LEGACY_DOC, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("prep")
    p.add_argument("--logs", nargs="+", required=True)
    p.add_argument("--temp", type=float, required=True)
    p.add_argument("--out", default="weights.dat")
    p.add_argument("--cols", type=int, nargs="+", default=[7, 8], help="1-based gamd.log columns that are summed to dV")
    p.add_argument("--skip", type=int, default=0, help="drop the first N frames (e.g. relaxation after a restart)")
    q = sp.add_parser("pmf")
    q.add_argument("--weights", required=True)
    q.add_argument("--cv", required=True)
    q.add_argument("--cvcol", type=int, default=2)
    q.add_argument("--cv2")
    q.add_argument("--cvcol2", type=int, default=2)
    q.add_argument("--temp", type=float, required=True)
    q.add_argument("--bins", type=int, default=50)
    q.add_argument("--cutoff", type=int, default=10)
    q.add_argument("--emax", type=float, default=12.0)
    q.add_argument("--method", default="cumulant", choices=["cumulant", "exp", "none"])
    q.add_argument("--blocks", type=int, default=4)
    q.add_argument("--range", type=float, nargs=2)
    q.add_argument("--range2", type=float, nargs=2)
    q.add_argument("--out", default="pmf")
    q.add_argument("--label")
    q.add_argument("--label2")
    a = ap.parse_args(argv)
    prep(a) if a.cmd == "prep" else pmf(a)


if __name__ == "__main__":
    main()
