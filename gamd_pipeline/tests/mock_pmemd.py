#!/usr/bin/env python3
# mock pmemd / pmemd.cuda for driver tests (no physics): parses the namelist, enforces GaMD rules, writes .out/.rst7/.nc/.mdinfo (+gamd.log, gamd-restart.dat)
import sys, re, os, random
a = sys.argv[1:]; g = lambda k: a[a.index(k) + 1] if k in a else None
I, O, R, C, X = g('-i'), g('-o'), g('-r'), g('-c'), g('-x')
txt = open(I).read(); kv = lambda k, d=None: (re.search(r'(?:^|[\s,])' + k + r'=\s*([-0-9.eE]+|\'[^\']*\')', txt) or [None, d])[1]
if os.environ.get('MOCK_FAIL_STAGE') and os.environ['MOCK_FAIL_STAGE'] in I: sys.stderr.write('ERROR: mock failure\n'); sys.exit(1)
t0 = 0.0
try: t0 = float(re.search(r'mock t=([-0-9.]+)', open(C).readline()).group(1))
except Exception: pass
imin = int(kv('imin', 0)); nst = int(float(kv('nstlim', 0))) if not imin else 0
out = [f'MOCK pmemd  input {I}']
if kv('ntr') == '1' and '-ref' not in a: out.append('ERROR ntr=1 without -ref'); open(O, 'w').write('\n'.join(out)); sys.exit(2)
if kv('ntr') != '1' and '-ref' in a: out.append('ERROR -ref without ntr=1'); open(O, 'w').write('\n'.join(out)); sys.exit(2)
if imin: open(O, 'w').write('\n'.join(out + [' minimization done'])); t1 = t0
else:
    dt = float(kv('dt')); ntpr = int(kv('ntpr')); ig = kv('ig'); irg = kv('irest_gamd'); igamd = kv('igamd')
    if igamd:
        nta = int(kv('ntave')); ntcmd = int(kv('ntcmd')); nteb = int(kv('nteb'))
        if irg == '1':
            if not os.path.exists('gamd-restart.dat'): sys.stderr.write('ERROR: gamd-restart.dat missing\n'); sys.exit(3)
        elif not (ntcmd % nta == 0 and nteb % nta == 0 and nst == ntcmd + nteb): sys.stderr.write('ERROR: ntcmd/nteb/nstlim inconsistent\n'); sys.exit(4)
    blow = (os.environ.get('MOCK_BLOWUP_STAGE') and os.environ['MOCK_BLOWUP_STAGE'] in I) or (os.environ.get('MOCK_SLOW_BLOWUP_STAGE') and os.environ['MOCK_SLOW_BLOWUP_STAGE'] in I)
    rnd = random.Random(int(ig) if ig and ig != '-1' else 1); relax = float(os.environ.get('MOCK_RELAX_NS', '0')); tbase_ns = float(os.environ.get('MOCK_T_OFFSET_NS', '0'))
    lines = list(out)
    for k in range(ntpr, nst + 1, ntpr):
        t = t0 + k * dt; tns = t / 1000.0
        ramp = max(0.0, 1.0 - tns / relax) * 8000.0 if relax > 0 else 0.0                  # EPtot relaxes linearly until MOCK_RELAX_NS
        lines += [f' NSTEP = {k:8d}   TIME(PS) = {t:10.3f}  TEMP(K) = {310 + rnd.gauss(0, .7):8.2f}  PRESS = {rnd.gauss(0, 50):7.1f}',
                  f' Etot   = {-450000 + rnd.gauss(0, 200):14.4f}  EKtot   = 119000.0000  EPtot      = {-562500 + ramp + rnd.gauss(0, 250):14.4f}',
                  f' EKCMT  = 35000.0000  VIRIAL  = 31000.0000  VOLUME     = ' + ('**************' if (blow and k > nst // 2) else f'{1744000 + rnd.gauss(0, 900):14.4f}'),
                  f'                                                    Density    = ' + (f'{0.515:12.4f}' if (blow and k > nst // 2) else f'{1.0351 + rnd.gauss(0, 0.0003):12.4f}'), ' ---', '']
    lines += [' A V E R A G E S   O V E R   x   S T E P S', ' NSTEP = 1   TIME(PS) = 0.0  TEMP(K) = 0.0  PRESS = 0.0', ' EPtot      = 0.0', ' VOLUME     = 0.0', ' Density    = 0.0']
    open(O, 'w').write('\n'.join(lines) + '\n'); t1 = t0 + nst * dt
    if os.environ.get('MOCK_SLOW_BLOWUP_STAGE') and os.environ['MOCK_SLOW_BLOWUP_STAGE'] in I:
        import time; time.sleep(30)          # stays alive: the watchdog must stop it
    if X: open(X, 'w').write('nc\n')
    if igamd:
        open('gamd.log', 'w').write('# Time(ps) step Etot Edih thrT thrD dV_tot dV_dih\n1 2 3 4 5 6 7 8\n')
        if irg != '1': open('gamd-restart.dat', 'w').write(f'Vmax Vmin Vavg sigmaV mock-{random.random()}\n')
open(R, 'w').write(f'mock t={t1}\nrestart after {I}\n'); open(g('-inf') or 'mdinfo', 'w').write('mdinfo\n')
