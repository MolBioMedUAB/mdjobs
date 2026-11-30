#!/usr/bin/env python3
"""
Writes molinfo_helix.pdb and plumed.dat for the OPES-explore run on helix alpha2 (biased CV: ALPHARMSD over --first..--last,
default 172-198; --monitor-ranges adds ALPHARMSD CVs that are only printed to COLVAR; ee/rg use --ee-first..--ee-last).
Only the Python standard library is used (runs on the HPC login/compute node).

The PDB serial of every atom is its 1-based position in the .gro file = the GROMACS/PLUMED atom number.
Glycine: PLUMED's ALPHARMSD uses one Gly hydrogen in place of CB. Only the hydrogen at the L-CB position (Amber name HA3)
is written, under the name given by --gly (HA1 for PLUMED <= 2.9, HA2 for newer); run_opes_gmx.sh tries both.
"""
import argparse, sys

ap = argparse.ArgumentParser()
ap.add_argument('--gro', default='alox5.gro')
ap.add_argument('--outdir', default='.')
ap.add_argument('--first', type=int, default=172)
ap.add_argument('--last', type=int, default=198)
ap.add_argument('--first2', type=int, default=0, help='second BIASED helicity CV (2D OPES): first residue; 0 = not used')
ap.add_argument('--last2', type=int, default=0)
ap.add_argument('--monitor-windows', default='', help="print EVERY six-residue ALPHARMSD window in this residue range (e.g. '172-198' = 22 windows) to windows.dat; never biased")
ap.add_argument('--monitor-ranges', default='', help="extra helicity CVs that are only PRINTED (not biased), e.g. '172-198 191-198'")
ap.add_argument('--ee-first', type=int, default=172, help='end-to-end distance and gyration radius are printed for this Calpha range')
ap.add_argument('--ee-last', type=int, default=198)
ap.add_argument('--gly', default='HA1', choices=['HA1', 'HA2'])
ap.add_argument('--cvarg', default='helix.lessthan', help="'helix.lessthan' or 'helix' depending on the PLUMED version")
ap.add_argument('--r0', type=float, default=0.08)
ap.add_argument('--temperature', type=float, default=310.0)
ap.add_argument('--barrier', type=float, default=50.0, help='kJ/mol')
ap.add_argument('--pace', type=int, default=500, help='MD steps between depositions (2 ps at 4 fs)')
ap.add_argument('--sigma-min', type=float, default=0.1)
ap.add_argument('--colvar-stride', type=int, default=500)
ap.add_argument('--state-stride', type=int, default=50000)
ap.add_argument('--restart', action='store_true')
ap.add_argument('--monitor', action='store_true', help='unbiased run: only print the CV (no OPES) to unbiased_colvar.dat')
ap.add_argument('--flush', type=int, default=0, help='FLUSH stride (default = --state-stride)')
a = ap.parse_args()

RESNAME = {'HIE': 'HIS', 'HID': 'HIS', 'HIP': 'HIS', 'CYX': 'CYS', 'CYM': 'CYS', 'ASH': 'ASP', 'GLH': 'GLU', 'LYN': 'LYS'}
lines = open(a.gro).read().splitlines()
n = int(lines[1])
atoms = []                                   # (serial, resnr, resname, atomname, x, y, z[A])
for i, l in enumerate(lines[2:2 + n]):
    atoms.append((i + 1, int(l[0:5]), l[5:10].strip(), l[10:15].strip(),
                  float(l[20:28]) * 10, float(l[28:36]) * 10, float(l[36:44]) * 10))

# protein atoms = everything before the first FE1 residue (MCPB residues sit inside the chain)
n_prot = next(s - 1 for s, rn, rname, an, *_ in atoms if rname == 'FE1')

mon = []
for tok in a.monitor_ranges.split():
    lo, hi = (int(x) for x in tok.split('-'))
    if (lo, hi) != (a.first, a.last) and (lo, hi) not in mon:
        mon.append((lo, hi))
two = a.first2 > 0 and a.last2 > 0
win = []
if a.monitor_windows.strip():
    wlo, whi = (int(x) for x in a.monitor_windows.strip().split('-'))
    win = list(range(wlo, whi - 4))      # window start residues; window = start..start+5
    if not win: sys.exit('--monitor-windows needs a range of at least 6 residues')
lo_all = min([a.first, a.ee_first] + ([wlo] if win else []) + ([a.first2] if two else []) + [m[0] for m in mon]); hi_all = max([a.last, a.ee_last] + ([whi] if win else []) + ([a.last2] if two else []) + [m[1] for m in mon])
pad = 12
rec = []
for s, rn, rname, an, x, y, z in atoms[:n_prot]:
    if not (lo_all - pad <= rn <= hi_all + pad):
        continue
    keep, name = an in ('N', 'CA', 'CB', 'C', 'O'), an
    if rname == 'GLY' and an == 'HA3':
        keep, name = True, a.gly
    if keep:
        rec.append((s, name, RESNAME.get(rname, rname), rn, x, y, z))
if not rec:
    sys.exit('no atoms found for the CV residues; check the .gro and --first/--last')
with open(f'{a.outdir}/molinfo_helix.pdb', 'w') as f:
    for s, name, rname, rn, x, y, z in rec:
        nm = (' ' + name.ljust(3)) if len(name) < 4 else name
        f.write(f'ATOM  {s % 100000:5d} {nm} {rname:>3s} A{rn:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00\n')
    f.write('END\n')

# the PDB serial field is only 5 digits; the CV atoms are far below 100000 here
assert max(r[0] for r in rec) < 100000

ca = [s for s, rn, rname, an, *_ in atoms[:n_prot] if an == 'CA' and a.ee_first <= rn <= a.ee_last]
seq = ' '.join(f'{rn}{rname}' for s, rn, rname, an, *_ in atoms[:n_prot] if an == 'CA' and a.first <= rn <= a.last)
print('CV residues:', seq, file=sys.stderr)
if two:
    print(f'CV2 residues: {a.first2}-{a.last2}', file=sys.stderr)

p = []
if a.restart:
    p.append('RESTART')
p += [
    f'WHOLEMOLECULES ENTITY0=1-{n_prot}',
    'MOLINFO MOLTYPE=protein STRUCTURE=molinfo_helix.pdb',
    f'helix: ALPHARMSD RESIDUES={a.first}-{a.last} TYPE=DRMSD LESS_THAN={{RATIONAL R_0={a.r0} NN=8 MM=12}}',
] + ([f'helix2: ALPHARMSD RESIDUES={a.first2}-{a.last2} TYPE=DRMSD LESS_THAN={{RATIONAL R_0={a.r0} NN=8 MM=12}}'] if two else []) + [f'w{w0}: ALPHARMSD RESIDUES={w0}-{w0 + 5} TYPE=DRMSD LESS_THAN={{RATIONAL R_0={a.r0} NN=8 MM=12}}' for w0 in win] + [f'hm_{lo}_{hi}: ALPHARMSD RESIDUES={lo}-{hi} TYPE=DRMSD LESS_THAN={{RATIONAL R_0={a.r0} NN=8 MM=12}}' for lo, hi in mon] + [
    f'ee: DISTANCE ATOMS={ca[0]},{ca[-1]}',
    'rg: GYRATION TYPE=RADIUS ATOMS=' + ','.join(map(str, ca)),
]
def lab(l): return f'{l}.lessthan' if a.cvarg.endswith('.lessthan') else l
cv2 = lab('helix2') if two else None
bias_args = a.cvarg + (',' + cv2 if two else '')
sigma_min = ','.join([str(a.sigma_min)] * (2 if two else 1))
wargs = ','.join(lab(f'w{w0}') for w0 in win)
extra = ''.join(',' + lab(f'hm_{lo}_{hi}') for lo, hi in mon)
if a.monitor:
    if win:
        p += [f'PRINT STRIDE={a.colvar_stride} ARG={wargs} FILE=unbiased_windows.dat']
    p += [f'PRINT STRIDE={a.colvar_stride} ARG={bias_args}{extra},ee,rg FILE=unbiased_colvar.dat', f'FLUSH STRIDE={a.flush or a.state_stride}']
else:
  if win:
    p += [f'PRINT STRIDE={a.colvar_stride} ARG={wargs} FILE=windows.dat']
  p += [
    f'opes: OPES_METAD_EXPLORE ARG={bias_args} PACE={a.pace} BARRIER={a.barrier} TEMP={a.temperature} '
    f'SIGMA=ADAPTIVE SIGMA_MIN={sigma_min} FILE=Kernels.data STATE_WFILE=State.data STATE_WSTRIDE={a.state_stride}'
    + (' STATE_RFILE=State.data' if a.restart else ''),
    f'PRINT STRIDE={a.colvar_stride} ARG={bias_args}{extra},ee,rg,opes.bias,opes.rct,opes.zed,opes.neff,opes.nker FILE=COLVAR',
    f'FLUSH STRIDE={a.flush or a.state_stride}',
  ]
open(f'{a.outdir}/plumed.dat', 'w').write('\n'.join(p) + '\n')
