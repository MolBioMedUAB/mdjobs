#!/bin/bash
# Driver tests with a mock engine (no GPU, no Amber). usage: bash run_tests.sh <package dir> <models dir with m.parm7 m.rst7 s.parm7 s.rst7> <work dir>
PKG=$(cd "$1" && pwd); MOD=$(cd "$2" && pwd); W=$3; rm -rf "$W"; mkdir -p "$W"; W=$(cd "$W" && pwd)
export PMEMD_CPU="$PKG/tests/mock_pmemd.py" PMEMD_GPU="$PKG/tests/mock_pmemd.py" CPPTRAJ=/nonexistent SAVE_COORDS=1
common() { export PROT_RES=1-672 TEMP=310; }
common
runit() {  # runit DIR SYSTEM PRM CRD HET [extra env assignments as KEY=VAL ...]
  local d=$1 sysn=$2 prm=$3 crd=$4 het=$5; shift 5; mkdir -p "$W/$d"; ( cd "$W/$d" && env SYSTEM=$sysn MODEL_PRMTOP="$MOD/$prm" MODEL_INPCRD="$MOD/$crd" HET_RES=$het "$@" bash "$PKG/run_MD.sh" > run.log 2>&1; echo $? > exit_code ); }
echo "A) solution, full flow, PROD_NS=50 GAMD_PROD_NS=50"; runit A solution s.parm7 s.rst7 673-675 PROD_NS=50 SEG_NS=25 GATE_WINDOW_NS=50 GAMD_PROD_NS=50
echo "   exit $(cat $W/A/exit_code)"; grep -E '^\[(run|skip|gate|info)' $W/A/run.log | sed -E 's/\(20[0-9: -]*\)//; s/engine: [^ ]+//' | cut -c1-150 | head -40
echo "B) membrane, same flow"; runit B membrane m.parm7 m.rst7 673-677 PROD_NS=50 SEG_NS=25 GATE_WINDOW_NS=50 GAMD_PROD_NS=50
echo "   exit $(cat $W/B/exit_code)"; ls $W/B/*.done | xargs -n1 basename | tr '\n' ' '; echo
echo "C) gate must FAIL (relaxation until 80 ns, window 50 ns at 100 ns), GaMD must not start"; runit C solution s.parm7 s.rst7 673-675 PROD_NS=100 SEG_NS=25 GATE_WINDOW_NS=50 MOCK_RELAX_NS=80
echo "   exit $(cat $W/C/exit_code)  (expect 3)"; tail -3 $W/C/run.log | cut -c1-200; ls $W/C | grep -c GaMD | sed 's/^/   GaMD files: /'
echo "D) same with GATE_EXTEND_NS=100: extends until it passes"; runit D solution s.parm7 s.rst7 673-675 PROD_NS=100 SEG_NS=25 GATE_WINDOW_NS=50 MOCK_RELAX_NS=80 GATE_EXTEND_NS=100 GAMD_PROD_NS=25
echo "   exit $(cat $W/D/exit_code)"; grep -E 'gate' $W/D/run.log | cut -c1-160; ls $W/D/ | grep -E '^07_Prod_[0-9]+\.done' | tr '\n' ' '; echo
echo "E) rerun A: everything skipped"; ( cd $W/A && env SYSTEM=solution MODEL_PRMTOP="$MOD/s.parm7" MODEL_INPCRD="$MOD/s.rst7" HET_RES=673-675 PROD_NS=50 SEG_NS=25 GATE_WINDOW_NS=50 GAMD_PROD_NS=50 bash "$PKG/run_MD.sh" 2>&1 | grep -cE '^\[run' | sed 's/^/   [run] lines on rerun: /' )
echo "F) config change in an existing run dir is refused"; ( cd $W/A && env SYSTEM=solution MODEL_PRMTOP="$MOD/s.parm7" MODEL_INPCRD="$MOD/s.rst7" HET_RES=673-675 TEMP=300 bash "$PKG/run_MD.sh" 2>&1 | head -2 | cut -c1-120 )
echo "G) dry runs"; runit G1 solution s.parm7 s.rst7 673-675 DRY_RUN=1; runit G2 membrane m.parm7 m.rst7 673-677 DRY_RUN=1
echo "   exit $(cat $W/G1/exit_code) $(cat $W/G2/exit_code)"; grep -E 'dry|DRY' $W/G1/run.log | cut -c1-150; ls $W/G2/dryrun/*.done | xargs -n1 basename | tr '\n' ' '; echo
echo "H) missing required variable / bad range"; ( cd $W && env SYSTEM=solution MODEL_PRMTOP="$MOD/s.parm7" MODEL_INPCRD="$MOD/s.rst7" HET_RES=673-9999 bash "$PKG/run_MD.sh" 2>&1 | head -3 | cut -c1-140 ); ( cd $W && env SYSTEM=solution MODEL_PRMTOP="$MOD/s.parm7" MODEL_INPCRD="$MOD/s.rst7" bash "$PKG/run_MD.sh" 2>&1 | head -1 | cut -c1-120 )
echo "I) engine failure is reported"; runit I solution s.parm7 s.rst7 673-675 MOCK_FAIL_STAGE=05_Back; echo "   exit $(cat $W/I/exit_code)"; tail -2 $W/I/run.log | cut -c1-140
echo "J) box blow-up in the GaMD equilibration is caught (stage not done, restart renamed)"; runit J solution s.parm7 s.rst7 673-675 PROD_NS=50 SEG_NS=25 GATE_WINDOW_NS=50 GAMD_PROD_NS=25 MOCK_BLOWUP_STAGE=09_GaMD
echo "   exit $(cat $W/J/exit_code) (expect 1)"; grep -E 'overflowed|density' $W/J/run.log | cut -c1-170 | head -3; ls $W/J | grep -E '09_GaMD_Equil\.(done|rst7\.FAILED)' | tr '\n' ' '; echo
echo "K) GaMD inputs: NVT by default, NPT on request"; grep -oE '(ntb|ntp)=[0-9]' $W/A/inputs/09_GaMD_Equil.in | tr '\n' ' '; runit K solution s.parm7 s.rst7 673-675 PROD_NS=50 SEG_NS=25 GATE_WINDOW_NS=50 GAMD_PROD_NS=25 GAMD_ENSEMBLE=npt; grep -oE '(ntb|ntp|barostat)=[0-9]' $W/K/inputs/09_GaMD_Equil.in | tr '\n' ' '; echo
echo "L) watchdog stops a running engine when fields overflow (engine would stay alive 30 s)"; SECONDS=0; runit L solution s.parm7 s.rst7 673-675 PROD_NS=50 SEG_NS=25 GATE_WINDOW_NS=50 GAMD_PROD_NS=25 MOCK_SLOW_BLOWUP_STAGE=07_Prod_002 WATCH_SEC=2
echo "   exit $(cat $W/L/exit_code) after $SECONDS s (expect 1, well below the 30 s the engine would have run)"; grep -E 'watch' $W/L/run.log | cut -c1-140
