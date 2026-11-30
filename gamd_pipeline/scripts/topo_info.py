#!/usr/bin/env python3
"""Read the residue layout of an Amber parm7 (stdlib only).
usage: topo_info.py model.parm7                       overview: atoms, residues, solute/solvent boundary, non-standard residue names
       topo_info.py model.parm7 --nsolute             print only NSOLUTE (number of the last solute residue); exit 1 if the layout is not 'solute first, then water/ions'
       topo_info.py model.parm7 --check 1-672 673-677 print the residue names at the edges of PROT_RES and HET_RES (or 'none'); exit 1 on an impossible range
Solvent = residues named WAT/HOH/SOL/TIP or a monovalent ion (Na+ K+ Cl- Li+ Rb+ Cs+ F- Br- I-). Ca2+/Mg2+/Zn2+ and similar count as SOLUTE (site metals).
"""
import sys
AA = set('ALA ARG ASN ASP CYS GLN GLU GLY HIS ILE LEU LYS MET PHE PRO SER THR TRP TYR VAL HID HIE HIP CYX CYM ASH GLH LYN HYP ACE NME NHE'.split())
SOLV = set('WAT HOH SOL TIP Na+ K+ Cl- Li+ Rb+ Cs+ F- Br- I-'.split())
def load(path):
    sec, cur = {}, None
    for line in open(path):
        if line.startswith('%FLAG'): cur = line.split()[1]; sec[cur] = []
        elif line.startswith('%'): continue
        elif cur in ('POINTERS', 'RESIDUE_POINTER'): sec[cur] += [int(x) for x in line.split()]
        elif cur == 'RESIDUE_LABEL': sec[cur] += [line.rstrip('\n')[i:i + 4].strip() for i in range(0, len(line.rstrip('\n')), 4)]
    n = sec['POINTERS'][0]; nres = sec['POINTERS'][11]
    return n, nres, sec['RESIDUE_LABEL'][:nres], sec['RESIDUE_POINTER'][:nres]
def layout(path):
    natom, nres, lab, rp = load(path)
    first_solv = next((i for i, x in enumerate(lab) if x in SOLV), nres)          # 0-based index = NSOLUTE as a 1-based residue number
    return natom, nres, lab, rp, first_solv, all(x in SOLV for x in lab[first_solv:])
def parse_range(s):
    a, b = (int(x) for x in s.split('-')) if '-' in s else (int(s), int(s)); return a, b
if __name__ == '__main__':
    if len(sys.argv) < 2: sys.exit(__doc__)
    natom, nres, lab, rp, fs, ok = layout(sys.argv[1])
    if '--nsolute' in sys.argv:
        if not ok or fs == nres: sys.exit(1)
        print(fs); sys.exit(0)
    if '--check' in sys.argv:
        bad = 0
        for what, s in zip(('PROT_RES', 'HET_RES'), sys.argv[sys.argv.index('--check') + 1:][:2]):
            if s.lower() == 'none': print(f'{what}: none'); continue
            a, b = parse_range(s)
            if not (1 <= a <= b <= fs): print(f'{what} {s}: outside the solute (1-{fs})'); bad = 1; continue
            print(f'{what} {s}: first {lab[a - 1]}{a}, last {lab[b - 1]}{b}  ({b - a + 1} residues; atoms {rp[a - 1]}-{(rp[b] - 1) if b < nres else natom})')
        print(f'residue after the solute: {lab[fs]}{fs + 1}' if fs < nres else 'no solvent found'); sys.exit(bad)
    print(f'{sys.argv[1]}: {natom} atoms, {nres} residues')
    print(f'NSOLUTE (last solute residue) = {fs}; solvent residues {fs + 1}-{nres}; solvent contiguous at the end: {ok}')
    print('non-standard residue names inside the solute (name: count, first-last):')
    names = {}
    for i, x in enumerate(lab[:fs]):
        if x not in AA: names.setdefault(x, []).append(i + 1)
    for k, v in names.items(): print(f'  {k}: {len(v)}, {v[0]}-{v[-1]}')
    print('check the protein/site ranges with:  topo_info.py model.parm7 --check <PROT_RES> <HET_RES|none>')
