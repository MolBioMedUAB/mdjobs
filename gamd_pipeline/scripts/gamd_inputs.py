#!/usr/bin/env python3
"""Write the GaMD equilibration and production inputs (default names 09_GaMD_Equil.in / 10_GaMD_Prod.in) derived from the rendered 07_Prod.in (same thermostat, barostat, cutoff, output format, &ewald), stdlib only.
usage: gamd_inputs.py --like inputs/07_Prod.in --parm model.parm7 --outdir inputs [--mode dual] [--sigma0P 6.0] [--sigma0D 6.0] [--iE 1] [--ntave N]
                      [--cmd-aves 10] [--eb-aves 10] [--prep-aves 2] [--traj-ps 100] [--equil-name NAME] [--prod-name NAME] [--ensemble npt|nvt]
modes: dual (igamd=3, default) | tot (1) | dih (2) | nb (4) | dualnb (5).  PPI-GaMD is intentionally not part of this pipeline.
ntave defaults to 4 x NATOM rounded up to a multiple of 10000 (Amber GaMD manual: about 4 x atoms); ntcmd = cmd-aves x ntave, nteb = eb-aves x ntave,
ntcmdprep = ntebprep = prep-aves x ntave. ntcmd and nteb must be multiples of ntave.
"""
import sys, re, os, argparse
# ---------- topology helpers ----------
def parm_sections(path):
    sec, cur = {}, None
    for line in open(path):
        if line.startswith('%FLAG'): cur = line.split()[1]; sec[cur] = []
        elif line.startswith('%FORMAT') or line.startswith('%COMMENT') or line.startswith('%VERSION'): continue
        elif cur in ('POINTERS', 'RESIDUE_POINTER'): sec[cur] += [int(x) for x in line.split()]
    return sec
def natom_nres_rp(path):
    s = parm_sections(path); return s['POINTERS'][0], s['POINTERS'][11], s['RESIDUE_POINTER']
def res_atoms(path, a, b):
    """1-based residues a..b (contiguous) -> first and last atom number"""
    n, nres, rp = natom_nres_rp(path); assert 1 <= a <= b <= nres, (a, b, nres)
    return rp[a - 1], (rp[b] - 1 if b < nres else n)

# ---------- minimal &cntrl reader / writer ----------
def split_top(s):
    out, cur, q = [], '', None
    for ch in s:
        if q:
            cur += ch
            if ch == q: q = None
        elif ch in '\'"': q = ch; cur += ch
        elif ch == ',': out.append(cur); cur = ''
        else: cur += ch
    out.append(cur); return [x.strip() for x in out if x.strip()]
def strip_comment(line):
    q = None
    for i, ch in enumerate(line):
        if q:
            if ch == q: q = None
        elif ch in '\'"': q = ch
        elif ch == '!': return line[:i]
    return line
def read_cntrl(path):
    txt = open(path).read()
    m = re.search(r'&cntrl(.*?)^\s*/\s*$', txt, re.S | re.M | re.I)
    assert m, f'no &cntrl block in {path}'
    body = ' '.join(strip_comment(l) for l in m.group(1).splitlines())
    kv = {}
    for item in split_top(body):
        k, v = item.split('=', 1); kv[k.strip().lower()] = v.strip()
    return kv, txt[m.end():].lstrip('\n')            # namelist + everything after it (&ewald ...)
def write_input(path, title, kv, tail):
    keys = list(kv); lines = [f' {title}', ' &cntrl']
    for k in keys: lines.append(f'   {k}={kv[k]},')
    lines.append(' /'); open(path, 'w').write('\n'.join(lines) + '\n' + (tail if tail.strip() else ''))

MODES = {'dual': (3, 'PD'), 'tot': (1, 'P'), 'dih': (2, 'D'), 'nb': (4, 'P'), 'dualnb': (5, 'PD')}
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--like', required=True); ap.add_argument('--parm', required=True); ap.add_argument('--outdir', default='inputs'); ap.add_argument('--mode', default='dual', choices=MODES)
    ap.add_argument('--sigma0P', type=float, default=6.0); ap.add_argument('--sigma0D', type=float, default=6.0); ap.add_argument('--iE', type=int, default=1, choices=(1, 2))
    ap.add_argument('--ntave', type=int); ap.add_argument('--cmd-aves', type=int, default=10); ap.add_argument('--eb-aves', type=int, default=10); ap.add_argument('--prep-aves', type=int, default=2)
    ap.add_argument('--traj-ps', type=float, default=100.0); ap.add_argument('--ensemble', default='npt', choices=['npt', 'nvt'], help='npt = keep the pressure coupling of --like; nvt = constant volume (ntb=1, ntp=0, no barostat keys)'); ap.add_argument('--equil-name', default='09_GaMD_Equil'); ap.add_argument('--prod-name', default='10_GaMD_Prod')
    a = ap.parse_args()
    kv, tail = read_cntrl(a.like); dt = float(kv['dt'])
    if dt > 0.0025: sys.exit(f'dt={dt} ps in {a.like}: this pipeline runs GaMD at 2 fs without HMR')
    if kv.get('barostat') == '2': print('[warn] 07_Prod.in uses the Monte Carlo barostat; GaMD with barostat=2 is not verified (PPI/Pep-GaMD do not support it). Use BAROSTAT=berendsen.', file=sys.stderr)
    natom, nres, _ = natom_nres_rp(a.parm)
    ntave = a.ntave or -(-4 * natom // 10000) * 10000
    ntcmd, nteb, prep = a.cmd_aves * ntave, a.eb_aves * ntave, a.prep_aves * ntave
    assert prep < ntcmd and prep < nteb, 'prep windows must be shorter than ntcmd and nteb'
    igamd, boosts = MODES[a.mode]
    if a.ensemble == 'nvt':
        for k in ('barostat', 'taup', 'pres0', 'comp', 'csurften', 'gamma_ten', 'ninterface'): kv.pop(k, None)
        kv['ntb'] = '1'; kv['ntp'] = '0'
    for k in ('ntr', 'restraint_wt', 'restraintmask', 'nmropt'): kv.pop(k, None)
    kv.update({'imin': '0', 'irest': '1', 'ntx': '5', 'ntt': '3'})
    kv['ntwx'] = str(max(1, int(round(a.traj_ps / dt)))); kv['ntpr'] = str(max(1, int(round(10.0 / dt)))); kv['ntwr'] = str(int(round(1000.0 / dt)))   # dt in ps
    def gamd_keys(equil):
        g = {'igamd': str(igamd), 'iE': str(a.iE), 'irest_gamd': '0' if equil else '1',
             'ntcmd': str(ntcmd if equil else 0), 'nteb': str(nteb if equil else 0), 'ntave': str(ntave),
             'ntcmdprep': str(prep if equil else 0), 'ntebprep': str(prep if equil else 0)}
        if 'P' in boosts: g['sigma0P'] = f'{a.sigma0P}'
        if 'D' in boosts: g['sigma0D'] = f'{a.sigma0D}'
        return g
    os.makedirs(a.outdir, exist_ok=True)
    for equil, fn in ((True, a.equil_name + '.in'), (False, a.prod_name + '.in')):
        k2 = dict(kv)
        k2['nstlim'] = str(ntcmd + nteb) if equil else str((int(25000 / dt) // ntave * ntave) or ntave)      # production: 25 ns segment rounded to a multiple of ntave (the driver overrides it)
        k2.update(gamd_keys(equil))
        title = f'GaMD {a.mode} (igamd={igamd}): ' + (f'cMD {ntcmd} + GaMD equilibration {nteb} steps (irest_gamd=0, writes gamd-restart.dat)' if equil else 'production (irest_gamd=1, reads gamd-restart.dat), segments set by run_MD.sh')
        write_input(os.path.join(a.outdir, fn), title, k2, tail)
    print(f'GaMD inputs: NATOM {natom} ntave {ntave} ntcmd {ntcmd} nteb {nteb} prep {prep} -> equilibration {(ntcmd + nteb) * dt / 1000:.1f} ns, mode {a.mode} (igamd={igamd}), dt {dt} ps')
if __name__ == '__main__': main()
