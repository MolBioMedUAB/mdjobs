#!/bin/bash
# Equilibration + production MD of a solvated (water-box) system, pmemd / pmemd.cuda.
# Stage layout follows the membrane package of amber-membrane-md-build (01_Min ... 08_Long) with isotropic pressure coupling and a chunked density stage.
# Run INSIDE a replica directory that holds 01_Min.in ... 08_Long.in and the topology/coordinates:
#     ${PFX}.parm7  ${PFX}_hmr.parm7  ${PFX}.rst7        (PFX defaults to alox5_sol)
# Restartable: a stage is skipped when NAME.done exists (written only after pmemd exited with status 0 and wrote NAME.rst7).
# Variables (all optional):
#   PFX        topology/coordinate prefix                      [alox5_sol]
#   REP        replica number, used for the random seeds       [1]   (ig = REP*100000 + stage index; ig=-1 can give identical seeds to jobs started in the same second)
#   PMEMD_CPU  command for 01_Min (CPU), e.g. "mpirun -np 16 $AMBERHOME/bin/pmemd.MPI"   [$AMBERHOME/bin/pmemd]
#   PMEMD_GPU  GPU engine                                      [$AMBERHOME/bin/pmemd.cuda]
#   DENS_CHUNKS number of 20 ps chunks of 04_Density           [5]   (every chunk is a fresh pmemd.cuda start, which rebuilds the GPU grid cells for the new box)
#   MAX_BOX_RESTARTS  automatic restarts of a stage of 04-06 that stopped with "Periodic box dimensions have changed too much"   [5]
#              (the remedy printed by pmemd.cuda itself: restart from the last restart file; the stage is then re-run in full from that file)
#   CPU_STAGES space-separated stage-name prefixes to run with PMEMD_CPU instead of the GPU, e.g. "04_Density" (fallback if the automatic restarts are not enough)   [none]
#   SEG_NS     length of one production segment in ns          [25]
#   PROD_NS    07_Prod (2 fs, unrestrained equilibration)      [100]
#   LONG_NS    08_Long (4 fs, HMR topology)                    [500]
#   SAVE_COORDS 1 = at the end of EVERY stage (01_Min included) copy the final restart to coords/NAME.rst7 and write coords/NAME.pdb   [1]
#   PDB_MASK   atoms written to the PDB (cpptraj mask), e.g. ':1-677' = solute only   [all atoms]
#   CPPTRAJ    cpptraj executable (default: cpptraj in PATH, else $AMBERHOME/bin/cpptraj); if missing, only the .rst7 copy is stored
set -euo pipefail
PFX=${PFX:-alox5_sol}; REP=${REP:-1}
PMEMD_CPU=${PMEMD_CPU:-${AMBERHOME:-}/bin/pmemd}; PMEMD_GPU=${PMEMD_GPU:-${AMBERHOME:-}/bin/pmemd.cuda}
DENS_CHUNKS=${DENS_CHUNKS:-5}; MAX_BOX_RESTARTS=${MAX_BOX_RESTARTS:-5}; CPU_STAGES=${CPU_STAGES:-}
SEG_NS=${SEG_NS:-25}; PROD_NS=${PROD_NS:-100}; LONG_NS=${LONG_NS:-500}
SAVE_COORDS=${SAVE_COORDS:-1}; PDB_MASK=${PDB_MASK:-}
CPPTRAJ=${CPPTRAJ:-$(command -v cpptraj || echo "${AMBERHOME:-}/bin/cpptraj")}
PRMTOP=${PFX}.parm7; HMASS=${PFX}_hmr.parm7; INPCRD=${PFX}.rst7
BOXMSG="Periodic box dimensions have changed too much"
for f in $PRMTOP $HMASS $INPCRD 01_Min.in 02_Min2.in 03_Heat.in 04_Density.in 05_Back.in 06_Calpha.in 07_Prod.in 08_Long.in; do
  [ -s "$f" ] || { echo "missing input: $f" >&2; exit 1; }; done
STAGE=0
# save_coords NAME PRMTOP: final coordinates of a stage -> coords/NAME.rst7 (copy of the restart) and coords/NAME.pdb (cpptraj, box in CRYST1)
save_coords() {
  [ "$SAVE_COORDS" = 1 ] || return 0
  mkdir -p coords; cp -f "$1.rst7" "coords/$1.rst7"
  if ! command -v "$CPPTRAJ" >/dev/null 2>&1; then echo "[warn] cpptraj not found ($CPPTRAJ): coords/$1.pdb not written" >&2; return 0; fi
  local strip=""; [ -n "$PDB_MASK" ] && strip="strip !($PDB_MASK)"
  printf 'parm %s\ntrajin %s.rst7\n%s\ntrajout coords/%s.pdb pdb\nrun\nquit\n' "$2" "$1" "$strip" "$1" | "$CPPTRAJ" > "coords/$1.cpptraj.log" 2>&1 \
    && rm -f "coords/$1.cpptraj.log" || echo "[warn] coords/$1.pdb failed, see coords/$1.cpptraj.log" >&2
}
# run NAME INPUT PRMTOP COORD ENGINE [REF] [NSTLIM] [BOXRETRY]
#   writes the stage-specific input NAME.mdin with its own seed / length; engine stdout+stderr go to NAME.log.
#   REF = "same" restrains to the coordinates the stage starts from (also after an automatic restart). BOXRETRY=1 allows the automatic box-change restarts.
run() {
  local name=$1 inp=$2 prm=$3 crd=$4 eng=$5 ref=${6:-} nst=${7:-} boxretry=${8:-0}
  STAGE=$((STAGE+1))
  if [ -f "$name.done" ]; then echo "[skip] $name"; return 0; fi
  local s; for s in $CPU_STAGES; do case "$name" in "$s"*) eng="$PMEMD_CPU";; esac; done
  local sedx="s/ig=-1/ig=$((REP*100000+STAGE))/"
  [ -n "$nst" ] && sedx="$sedx; s/nstlim=[0-9]+/nstlim=$nst/"
  sed -E "$sedx" "$inp" > "$name.mdin"
  local try=0 rc opt
  while :; do
    opt=""; [ "$ref" = same ] && opt="-ref $crd"
    case "$inp" in 01_Min.in|02_Min2.in) ;; *) opt="$opt -x $name.nc";; esac
    echo "[run ] $name  ($(date '+%F %T'))  engine: $eng  start: $crd"
    rc=0; $eng -O -i "$name.mdin" -o "$name.out" -p "$prm" -c "$crd" -r "$name.rst7" $opt -inf "$name.mdinfo" > "$name.log" 2>&1 || rc=$?
    if grep -qs "$BOXMSG" "$name.log" "$name.out"; then
      if [ "$boxretry" != 1 ] || [ "$try" -ge "$MAX_BOX_RESTARTS" ]; then
        echo "$name: pmemd stopped with '$BOXMSG' (restarts used: $try). See $name.log; options: raise MAX_BOX_RESTARTS, or run the stage on the CPU (CPU_STAGES=\"${name%_[0-9][0-9][0-9]}\")." >&2; exit 1; fi
      [ -s "$name.rst7" ] && [ "$name.rst7" -nt "$name.mdin" ] || {
        echo "$name: box-change stop before the first restart was written; run this stage on the CPU: CPU_STAGES=\"${name%_[0-9][0-9][0-9]}\" (with PMEMD_CPU set to pmemd.MPI)" >&2; exit 1; }
      try=$((try+1)); mv -f "$name.rst7" "$name.boxrestart$try.rst7"; crd="$name.boxrestart$try.rst7"
      echo "[box ] $name: box changed too much for the GPU grid; restart $try of $MAX_BOX_RESTARTS from $crd (the stage is re-run in full)"
      continue
    fi
    [ "$rc" -eq 0 ] || { echo "$name: engine exited with status $rc; last lines of $name.log:" >&2; tail -n 15 "$name.log" >&2; exit 1; }
    break
  done
  [ -s "$name.rst7" ] || { echo "$name: no restart written" >&2; exit 1; }
  if grep -v "MC Barostat" "$name.out" | grep -qE "[^A-Za-z]NaN[^A-Za-z]|vlimit exceeded"; then echo "$name: numerical problem in $name.out" >&2; exit 1; fi
  local dens; dens=$(awk '/A V E R A G E S/{f=1} f&&/Density/{print $NF; exit}' "$name.out" 2>/dev/null || true)
  [ -n "$dens" ] && echo "[info] $name: average density $dens g/cc"
  save_coords "$name" "$prm"
  touch "$name.done"
}
## minimisation: 01 with the solute heavy atoms restrained to the starting structure (CPU), 02 unrestrained (GPU)
run 01_Min   01_Min.in   $PRMTOP $INPCRD       "$PMEMD_CPU" same
run 02_Min2  02_Min2.in  $PRMTOP 01_Min.rst7   "$PMEMD_GPU"
## heating at constant volume, solute restrained (reference = the coordinates each stage starts from)
run 03_Heat  03_Heat.in  $PRMTOP 02_Min2.rst7  "$PMEMD_GPU" same
## density equilibration in short chunks: a tleap water box starts ~10 % below the equilibrium density
prev=03_Heat.rst7
for i in $(seq 1 "$DENS_CHUNKS"); do
  n=$(printf "04_Density_%03d" "$i")
  run $n 04_Density.in $PRMTOP $prev "$PMEMD_GPU" same "" 1
  prev=$n.rst7
done
## restrained equilibration: backbone, then C-alpha
run 05_Back   05_Back.in   $PRMTOP $prev          "$PMEMD_GPU" same "" 1
run 06_Calpha 06_Calpha.in $PRMTOP 05_Back.rst7   "$PMEMD_GPU" same "" 1
## unrestrained equilibration, 2 fs: 500,000 steps per ns
prev=06_Calpha.rst7; left=$PROD_NS; i=1
while [ "$left" -gt 0 ]; do
  ns=$(( left < SEG_NS ? left : SEG_NS )); n=$(printf "07_Prod_%03d" $i)
  run $n 07_Prod.in $PRMTOP $prev "$PMEMD_GPU" "" $((ns*500000))
  prev=$n.rst7; left=$((left-ns)); i=$((i+1))
done
## production, 4 fs with the hydrogen-mass-repartitioned topology: 250,000 steps per ns
left=$LONG_NS; i=1
while [ "$left" -gt 0 ]; do
  ns=$(( left < SEG_NS ? left : SEG_NS )); n=$(printf "08_Long_%03d" $i)
  run $n 08_Long.in $HMASS $prev "$PMEMD_GPU" "" $((ns*250000))
  prev=$n.rst7; left=$((left-ns)); i=$((i+1))
done
echo "all stages finished: $(date '+%F %T')"
