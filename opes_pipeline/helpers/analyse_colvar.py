#!/usr/bin/env python3
"""Quick convergence diagnostics for a PLUMED OPES_METAD_EXPLORE COLVAR (any column layout; names are read from the #! FIELDS line).

usage: python analyse_colvar.py COLVAR --cv helix_lessthan [--cv2 helix2_lessthan] --barrier 80 [--temperature 310]
                                [--block-ns 10] [--lo 7 --hi 13] [--bins 0:16:0.5]
Prints, for the first CV: block means, round trips between --lo and --hi, the Kish effective sample size of the weights
w = exp((opes.bias - opes.rct)/kT) (whole run and halves) and a reweighted free-energy profile of the two halves, as a
convergence check. If the halves disagree or the ESS is a few per cent or less, do NOT quote the profile.
"""
import argparse, numpy as np
ap = argparse.ArgumentParser()
ap.add_argument('colvar'); ap.add_argument('--cv', default=None); ap.add_argument('--barrier', type=float, required=True)
ap.add_argument('--temperature', type=float, default=310.0); ap.add_argument('--block-ns', type=float, default=10.0)
ap.add_argument('--lo', type=float, default=7.0); ap.add_argument('--hi', type=float, default=13.0)
ap.add_argument('--bins', default='0:16:0.5'); ap.add_argument('--skip-ns', type=float, default=0.0)
a = ap.parse_args()
names = open(a.colvar).readline().split()[2:]
d = np.loadtxt(a.colvar, comments='#')
col = {n: i for i, n in enumerate(names)}
cvn = a.cv or names[1]
t = d[:, 0] / 1000; m0 = t >= a.skip_ns; t = t[m0]
cv = d[m0, col[cvn]]; bias = d[m0, col['opes.bias']]; rct = d[m0, col['opes.rct']]
kT = 0.0083144626 * a.temperature; gamma = a.barrier / kT
print(f'{a.colvar}: {len(t)} frames, {t[0]:.1f}-{t[-1]:.1f} ns, CV={cvn}, kT={kT:.3f}, gamma={gamma:.1f}')
lw = (bias - rct) / kT
def ess(x):
    w = np.exp(x - x.max()); return w.sum() ** 2 / (w ** 2).sum() / len(w)
print('\nblock means (ns, mean CV, min, max, rct):')
edges = np.arange(t[0], t[-1] + a.block_ns, a.block_ns)
for lo_, hi_ in zip(edges[:-1], edges[1:]):
    s = (t >= lo_) & (t < hi_)
    if s.sum(): print(f'  {lo_:7.1f}-{hi_:7.1f}  {cv[s].mean():6.2f} {cv[s].min():6.2f} {cv[s].max():6.2f}  rct={rct[s][-1]:7.2f}')
st = 0; ev = []
for i, x in enumerate(cv):
    s_ = -1 if x < a.lo else (1 if x > a.hi else 0)
    if s_ != 0 and s_ != st:
        if st != 0: ev.append(t[i])
        st = s_
print(f'\ntransitions between CV<{a.lo} and CV>{a.hi}: {len(ev)} (~{len(ev)//2} round trips)')
h = len(t) // 2
print(f'Kish ESS fraction: all {ess(lw):.4f}  first half {ess(lw[:h]):.4f}  second half {ess(lw[h:]):.4f}')
lo_b, hi_b, w_b = (float(x) for x in a.bins.split(':')); bins = np.arange(lo_b, hi_b + w_b / 2, w_b); cen = 0.5 * (bins[1:] + bins[:-1])
def fes(sl):
    x = lw[sl]; w = np.exp(x - x.max()); hh, _ = np.histogram(cv[sl], bins=bins, weights=w); p = hh / hh.sum()
    with np.errstate(divide='ignore'): F = -kT * np.log(p)
    return F - np.nanmin(F[np.isfinite(F)])
F1, F2 = fes(slice(0, h)), fes(slice(h, None)); hb, _ = np.histogram(cv, bins=bins)
print('\nCV bin   F(first half)  F(second half)  frames   [kJ/mol; inf = not visited]')
for i in range(len(cen)): print(f'{cen[i]:6.2f} {F1[i]:12.1f} {F2[i]:14.1f} {hb[i]:9d}')
