#!/usr/bin/env python3
"""Render the stage inputs 01_Min ... 07_Prod from templates/<SYSTEM>/ into an output folder (stdlib only).
All settings come from environment variables (set in run_MD.slurm / the shell):
  SYSTEM membrane|solution, PROT_RES (e.g. 1-672), HET_RES (e.g. 673-677 or none), NSOLUTE, TEMP, CUT, BAROSTAT berendsen|mc, PROD_NS, TRAJ_PS
usage: render_inputs.py OUTDIR
Writes OUTDIR/*.in and OUTDIR/rendered.env (the settings that must not change between restarts of the same run).
"""
import os, sys, re
HERE = os.path.dirname(os.path.abspath(__file__))
def need(k):
    v = os.environ.get(k, '')
    if not v: sys.exit(f'render_inputs: environment variable {k} is not set')
    return v
def main():
    out = sys.argv[1] if len(sys.argv) > 1 else 'inputs'; system = need('SYSTEM')
    if system not in ('membrane', 'solution'): sys.exit('SYSTEM must be membrane or solution')
    pm = need('PROT_RES'); hm = need('HET_RES'); hm = '' if hm.lower() == 'none' else hm
    nsol = int(need('NSOLUTE')); temp = f"{float(need('TEMP')):.1f}"; cut = f"{float(need('CUT')):.1f}"; baro = need('BAROSTAT')
    pns = int(need('PROD_NS')); tps = float(need('TRAJ_PS'))
    if baro not in ('berendsen', 'mc'): sys.exit('BAROSTAT must be berendsen or mc')
    if not re.fullmatch(r'\d+-\d+', pm) or (hm and not re.fullmatch(r'\d+-\d+', hm)): sys.exit('PROT_RES / HET_RES must look like 1-672 (HET_RES may be none)')
    bb, ca = f":{pm}@CA,C,N", f":{pm}@CA"
    if hm: bb, ca = f":{hm} | " + bb, f":{hm} | " + ca
    het_txt = f" + hetero residues {hm}" if hm else ''
    R = {'@TEMP@': temp, '@CUT@': cut, '@SOLUTE_MASK@': f":1-{nsol}", '@SOLUTE_HEAVY@': f":1-{nsol} & !@H=", '@RESTR_BB@': bb, '@RESTR_CA@': ca,
         '@DESC_HEAVY@': f"residues 1-{nsol}, no hydrogens", '@DESC_SOLUTE@': f"residues 1-{nsol}",
         '@DESC_BB@': f"protein backbone N,CA,C ({pm})" + het_txt, '@DESC_CA@': f"protein CA ({pm})" + het_txt,
         '@PROD_NS@': str(pns), '@NSTLIM_PROD@': str(pns * 500000), '@NTWX_PROD@': str(int(round(tps * 500))),
         '@BAROSTAT@': ' barostat=2,' if baro == 'mc' else (' barostat=1, taup=1.0,' if system == 'solution' else ' barostat=1,'),
         '@BARO_TEXT@': 'Monte Carlo' if baro == 'mc' else 'Berendsen'}
    src = os.path.join(HERE, '..', 'templates', system); os.makedirs(out, exist_ok=True); n = 0
    for f in sorted(os.listdir(src)):
        if not f.endswith('.in'): continue
        s = open(os.path.join(src, f)).read()
        for k, v in R.items(): s = s.replace(k, v)
        left = re.findall(r'@[A-Z_]+@', s)
        if left: sys.exit(f'{f}: unresolved tokens {left}')
        open(os.path.join(out, f), 'w').write(s); n += 1
    keys = ['SYSTEM', 'PROT_RES', 'HET_RES', 'NSOLUTE', 'TEMP', 'CUT', 'BAROSTAT', 'TRAJ_PS']
    open(os.path.join(out, 'rendered.env'), 'w').write(''.join(f"{k}={os.environ[k]}\n" for k in keys))
    print(f'rendered {n} inputs for {system} into {out}/  (solute :1-{nsol}; backbone mask "{bb}"; CA mask "{ca}")')
if __name__ == '__main__': main()
