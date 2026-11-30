#!/usr/bin/env python3
"""Stabilization check of the unrestrained equilibration (07_Prod) before the GaMD statistics are collected. Stdlib only.

Reads pmemd .out files (per-step blocks, stops at 'A V E R A G E S') or a TSV (t_ps temp eptot volume density), takes the last --window-ns,
splits it into --blocks equal blocks, and tests each observable for a DRIFT across the window:
  EPtot, VOLUME, Density, TEMP.
Per observable: block means -> least-squares slope -> drift = slope x window. The observable PASSES if the drift is not significant
(|slope| < t(0.975, blocks-2) x SE_slope) OR is practically small (|drift| <= tol x |mean|; TEMP: |drift| <= 0.5 K). In addition |mean(TEMP) - target| <= 1 K.
Exit code: 0 = all pass, 1 = at least one fails, 2 = not enough data / parse problem.
This tests SYSTEM-level stabilization (energy, box volume, density, thermostat). It does not test the protein conformation or membrane thickness;
those belong to the cpptraj analysis, and slow conformational change is what GaMD is meant to explore.

usage: check_equil.py --glob '07_Prod_*.out' [--window-ns 75] [--blocks 6] [--temp 310] [--out equil_check.txt] [--tsv-out series.tsv]
       check_equil.py --tsv series.tsv --window-ns 75 ...
       add --end-ns T to evaluate the window that ends at T ns instead of the end of the data (for calibration on old runs)
"""
import sys, re, glob, argparse, math
TOL_REL = {'EPtot': 5e-4, 'VOLUME': 1e-3, 'Density': 1e-3}      # practical tolerance on the relative drift across the window; calibrated on a real 600 ns membrane run (see README)
TOL_ABS_TEMP = 0.5
T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 10: 2.228, 12: 2.179}
RX_T = re.compile(r'NSTEP\s*=\s*(\d+)\s+TIME\(PS\)\s*=\s*([-\d.]+)\s+TEMP\(K\)\s*=\s*([-\d.]+)')
RX_E = re.compile(r'EPtot\s*=\s*([-\d.]+)'); RX_V = re.compile(r'VOLUME\s*=\s*([-\d.]+)'); RX_D = re.compile(r'Density\s*=\s*([-\d.]+)')
def read_out(path):
    rows, cur = [], None
    for line in open(path, errors='replace'):
        if 'A V E R A G E S' in line: break
        m = RX_T.search(line)
        if m:
            if cur and len(cur) == 5: rows.append(cur)
            cur = [float(m.group(2)), float(m.group(3))]
            continue
        if cur is None: continue
        for rx in (RX_E, RX_V, RX_D):
            m = rx.search(line)
            if m: cur.append(float(m.group(1)))
        if len(cur) > 5: cur = cur[:5]
    if cur and len(cur) == 5: rows.append(cur)
    return rows              # [t_ps, temp, eptot, volume, density]
def load(a):
    rows, last, off = [], None, 0.0
    if a.tsv:
        for l in open(a.tsv):
            if l.strip() and not l.startswith('#'): rows.append([float(x) for x in l.split()[:5]])
        return rows
    files = sorted(glob.glob(a.glob)); 
    if not files: sys.exit(f'no files match {a.glob}')
    for f in files:
        r = read_out(f)
        if not r: sys.exit(f'{f}: no per-step blocks with EPtot/VOLUME/Density found (is it a pmemd .out of an NPT run with ntpr>0?)')
        if last is not None and r[0][0] <= last: off = last - r[0][0] + (r[1][0] - r[0][0] if len(r) > 1 else 0)   # time column restarted: continue the axis
        for x in r: rows.append([x[0] + off] + x[1:])
        last = rows[-1][0]
    return rows
def ols(x, y):
    n = len(x); mx = sum(x) / n; my = sum(y) / n; sxx = sum((a - mx) ** 2 for a in x); sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    b = sxy / sxx; res = sum((yy - (my + b * (xx - mx))) ** 2 for xx, yy in zip(x, y)); se = math.sqrt(res / (n - 2) / sxx) if n > 2 else float('nan')
    return b, se
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--glob'); ap.add_argument('--tsv'); ap.add_argument('--window-ns', type=float, default=75.0); ap.add_argument('--blocks', type=int, default=6)
    ap.add_argument('--temp', type=float, default=310.0); ap.add_argument('--end-ns', type=float); ap.add_argument('--out'); ap.add_argument('--tsv-out')
    a = ap.parse_args()
    if not (a.glob or a.tsv): sys.exit(__doc__)
    rows = load(a)
    if a.tsv_out: open(a.tsv_out, 'w').write('# t_ps temp eptot volume density\n' + ''.join(' '.join(f'{v:.6g}' for v in r) + '\n' for r in rows))
    dts = sorted(rows[i + 1][0] - rows[i][0] for i in range(min(len(rows) - 1, 200))); dt0 = dts[len(dts) // 2] if dts else 0.0   # output interval: the first sample is one interval after the start
    t0 = rows[0][0] - dt0; tend = (a.end_ns * 1000.0 + t0) if a.end_ns else rows[-1][0]; W = a.window_ns * 1000.0
    if tend - t0 < W - 1e-6: print(f'not enough data: {(tend - t0) / 1000:.1f} ns available, window {a.window_ns} ns'); sys.exit(2)
    win = [r for r in rows if tend - W < r[0] <= tend]; edges = [tend - W + i * W / a.blocks for i in range(a.blocks + 1)]
    tcrit = T975.get(a.blocks - 2, 2.776)
    lines = [f'stabilization check: window {(tend - W - t0) / 1000:.1f}-{(tend - t0) / 1000:.1f} ns of {(rows[-1][0] - t0) / 1000:.1f} ns, {len(win)} samples, {a.blocks} blocks of {a.window_ns / a.blocks:.1f} ns']
    lines.append(f'{"observable":9s} {"mean":>14s} {"drift/window":>14s} {"rel.drift":>10s} {"+-2.8 SE":>11s}  verdict'); ok_all = True; names = ['TEMP', 'EPtot', 'VOLUME', 'Density']
    for j, nm in zip((1, 2, 3, 4), names):
        bm, bt = [], []
        for i in range(a.blocks):
            v = [r[j] for r in win if edges[i] < r[0] <= edges[i + 1]]
            if not v: print('empty block: output interval too coarse for the window'); sys.exit(2)
            bm.append(sum(v) / len(v)); bt.append(0.5 * (edges[i] + edges[i + 1]) / 1000.0)           # ns
        slope, se = ols(bt, bm); drift = slope * a.window_ns; sed = tcrit * se * a.window_ns; mean = sum(r[j] for r in win) / len(win); rel = abs(drift) / abs(mean)
        signif = abs(drift) > sed
        small = (abs(drift) <= TOL_ABS_TEMP) if nm == 'TEMP' else (rel <= TOL_REL[nm])
        ok = (not signif) or small
        if nm == 'TEMP' and abs(mean - a.temp) > 1.0: ok = False
        ok_all &= ok
        why = 'ok: drift not significant' if (not signif) else ('ok: significant but small' if small else 'FAIL: significant drift above tolerance')
        if nm == 'TEMP' and abs(mean - a.temp) > 1.0: why = f'FAIL: mean differs from target {a.temp} K by more than 1 K'
        lines.append(f'{nm:9s} {mean:14.4f} {drift:14.4f} {100 * rel:9.4f}% {sed:11.4f}  {why}')
    lines.append('RESULT: ' + ('PASS' if ok_all else 'FAIL') + ' (system-level observables only)')
    txt = '\n'.join(lines); print(txt)
    if a.out: open(a.out, 'w').write(txt + '\n')
    sys.exit(0 if ok_all else 1)
if __name__ == '__main__': main()
