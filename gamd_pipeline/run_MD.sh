#!/bin/bash
# Equilibration MD (01 .. 07_Prod) -> automatic stabilization check -> GaMD equilibration + production, for ANY model, in Amber pmemd / pmemd.cuda.
# Nothing system-specific is stored in this script: model files, system type, residue ranges and all options come from variables
# (set them in the CONFIG block of run_MD.slurm, or export them before `bash run_MD.sh`). Run it INSIDE the (empty or resumed) replica directory.
#
# REQUIRED variables
#   SYSTEM         membrane | solution            (selects templates/<SYSTEM>/: coupling, restraints and stage layout of that system type)
#   MODEL_PRMTOP   topology (parm7)               MODEL_INPCRD   starting coordinates (rst7)        [absolute, or relative to the directory you start this script in]
#   PROT_RES       protein residues, e.g. 1-672 (backbone N,CA,C and CA restraint masks)
#   HET_RES        residues restrained with the protein (metal site, bound ions), e.g. 673-677, or none
# OPTIONAL variables (defaults in brackets)
#   NSOLUTE        last solute residue; detected from the topology (first water/monovalent ion) when empty
#   REP [1]        replica number: random seeds ig = REP*100000 + stage index (GaMD: +9000)
#   TEMP [310.0]  CUT [10.0]  BAROSTAT [berendsen] (mc is refused for GaMD)  TRAJ_PS [100]
#   PROD_NS [250]  unrestrained equilibration stage (2 fs) length;  SEG_NS [25] segment length (ns) of that stage and of GaMD production
#   GATE [on]  GATE_WINDOW_NS [75]  GATE_BLOCKS [6]  GATE_EXTEND_NS [0]   stabilization check after PROD_NS; on failure the run stops with exit code 3,
#              unless up to GATE_EXTEND_NS more ns (whole segments) are allowed. GATE=off skips the check.
#   GAMD [1]  0 = stop after the stabilization check.  GAMD_MODE [dual]  GAMD_PROD_NS [500]  GAMD_SIGMA0P/GAMD_SIGMA0D [6.0]  GAMD_IE [1]
#   GAMD_CMD_AVES [10]  GAMD_EB_AVES [10]  GAMD_PREP_AVES [2]  (ntcmd, nteb and the prep steps in units of ntave = 4 x NATOM)  GAMD_START (restart file; default = end of the equilibration stage)
#   GAMD_EQUIL [09_GaMD_Equil]  GAMD_PROD [10_GaMD_Prod]   names of the generated GaMD stages
#   PROD_PREFIX [07]  number prefix of the unrestrained stage template (templates with a smaller prefix are the setup stages, run in name order)
#   CHUNKED_STAGES [Density]  name suffixes of setup stages run as DENS_CHUNKS short chunks [5] (each chunk restarts pmemd.cuda, rebuilding its grid for the new box)
#   GAMD_ENSEMBLE [nvt]  nvt = GaMD stages at constant volume (box of the end of the 07 stage); npt = same barostat as the 07 stage
#   WATCH_SEC [120]  while an MD stage runs, its .out is checked this often and the engine is stopped when fields overflow (****)
#   SANITY [on]  DENSITY_MIN [0.90]  DENSITY_MAX [1.20]  per-stage check of every MD stage: fields overflowed to **** fail the stage; for the 07 and GaMD stages the density of every output block must stay inside the window
#   MAX_BOX_RESTARTS [5]  CPU_STAGES [none]  PMEMD_CPU PMEMD_GPU [$AMBERHOME/bin/pmemd, pmemd.cuda]  SAVE_COORDS [1]  PDB_MASK []  CPPTRAJ  PYTHON [python3]
#   SCRIPTS_DIR (where this script lives)  TEMPLATES_DIR [$SCRIPTS_DIR/templates]  HELPERS_DIR [$SCRIPTS_DIR/scripts]
#   DRY_RUN [0]    1 = tiny version of EVERY stage in ./dryrun with the real engines (a few steps each, no gate), to test inputs/masks/engines before a long job
# Restartable: a stage is skipped when NAME.done exists. Re-running with the same variables continues; changing the model, SYSTEM, masks, TEMP, CUT, BAROSTAT, TRAJ_PS or SEG_NS
# of an existing run directory is refused (ALLOW_CONFIG_CHANGE=1 overrides).
# Exit codes: 0 finished, 1 error, 3 stabilization check failed (or could not be evaluated).
set -euo pipefail
SCRIPTS_DIR=${SCRIPTS_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}
TEMPLATES_DIR=${TEMPLATES_DIR:-$SCRIPTS_DIR/templates}; HELPERS_DIR=${HELPERS_DIR:-$SCRIPTS_DIR/scripts}; PYTHON=${PYTHON:-python3}
for v in SYSTEM MODEL_PRMTOP MODEL_INPCRD PROT_RES HET_RES; do [ -n "${!v:-}" ] || { echo "run_MD.sh: $v is not set (see the header of this script / the CONFIG block of run_MD.slurm)" >&2; exit 1; }; done
abspath() { [ -e "$1" ] || { echo "run_MD.sh: file not found: $1" >&2; exit 1; }; case "$1" in /*) echo "$1";; *) echo "$(cd "$(dirname "$1")" && pwd)/$(basename "$1")";; esac; }
MODEL_PRMTOP=$(abspath "$MODEL_PRMTOP"); MODEL_INPCRD=$(abspath "$MODEL_INPCRD"); [ -d "$TEMPLATES_DIR/$SYSTEM" ] || { echo "no templates for SYSTEM=$SYSTEM in $TEMPLATES_DIR" >&2; exit 1; }
REP=${REP:-1}; TEMP=${TEMP:-310.0}; CUT=${CUT:-10.0}; BAROSTAT=${BAROSTAT:-berendsen}; TRAJ_PS=${TRAJ_PS:-100}; PROD_NS=${PROD_NS:-250}; SEG_NS=${SEG_NS:-25}
GATE=${GATE:-on}; GATE_WINDOW_NS=${GATE_WINDOW_NS:-75}; GATE_BLOCKS=${GATE_BLOCKS:-6}; GATE_EXTEND_NS=${GATE_EXTEND_NS:-0}
GAMD=${GAMD:-1}; GAMD_MODE=${GAMD_MODE:-dual}; GAMD_PROD_NS=${GAMD_PROD_NS:-500}; GAMD_SIGMA0P=${GAMD_SIGMA0P:-6.0}; GAMD_SIGMA0D=${GAMD_SIGMA0D:-6.0}; GAMD_IE=${GAMD_IE:-1}
GAMD_CMD_AVES=${GAMD_CMD_AVES:-10}; GAMD_EB_AVES=${GAMD_EB_AVES:-10}; GAMD_PREP_AVES=${GAMD_PREP_AVES:-2}; GAMD_START=${GAMD_START:-}
GAMD_ENSEMBLE=${GAMD_ENSEMBLE:-nvt}; SANITY=${SANITY:-on}; WATCH_SEC=${WATCH_SEC:-120}; DENSITY_MIN=${DENSITY_MIN:-0.90}; DENSITY_MAX=${DENSITY_MAX:-1.20}
GAMD_EQUIL=${GAMD_EQUIL:-09_GaMD_Equil}; GAMD_PROD=${GAMD_PROD:-10_GaMD_Prod}; PROD_PREFIX=${PROD_PREFIX:-07}
CHUNKED_STAGES=${CHUNKED_STAGES:-Density}; DENS_CHUNKS=${DENS_CHUNKS:-5}; MAX_BOX_RESTARTS=${MAX_BOX_RESTARTS:-5}; CPU_STAGES=${CPU_STAGES:-}
PMEMD_CPU=${PMEMD_CPU:-${AMBERHOME:-}/bin/pmemd}; PMEMD_GPU=${PMEMD_GPU:-${AMBERHOME:-}/bin/pmemd.cuda}; SAVE_COORDS=${SAVE_COORDS:-1}; PDB_MASK=${PDB_MASK:-}
CPPTRAJ=${CPPTRAJ:-$(command -v cpptraj || echo "${AMBERHOME:-}/bin/cpptraj")}; DRY_RUN=${DRY_RUN:-0}; ALLOW_CONFIG_CHANGE=${ALLOW_CONFIG_CHANGE:-0}
[ "$GAMD" = 1 ] && [ "$BAROSTAT" = mc ] && { echo "BAROSTAT=mc is not used with GaMD (not verified); set BAROSTAT=berendsen or GAMD=0" >&2; exit 1; }
if [ -z "${NSOLUTE:-}" ]; then NSOLUTE=$($PYTHON "$HELPERS_DIR/topo_info.py" "$MODEL_PRMTOP" --nsolute) || { echo "cannot detect NSOLUTE (layout is not solute followed by water/ions); set NSOLUTE" >&2; exit 1; }; fi
[ -n "${GAMD_START:-}" ] && GAMD_START=$(abspath "$GAMD_START")
echo "[info] SYSTEM=$SYSTEM  model: $MODEL_PRMTOP + $MODEL_INPCRD"; $PYTHON "$HELPERS_DIR/topo_info.py" "$MODEL_PRMTOP" --check "$PROT_RES" "$HET_RES" | sed 's/^/[info] /'
export SYSTEM PROT_RES HET_RES NSOLUTE TEMP CUT BAROSTAT TRAJ_PS PROD_NS
if [ "$DRY_RUN" = 1 ]; then mkdir -p dryrun; cd dryrun; SEG_NS=1; fi
# --- refuse a changed configuration in an existing run directory
SNAP="SYSTEM=$SYSTEM MODEL_PRMTOP=$MODEL_PRMTOP MODEL_INPCRD=$MODEL_INPCRD PROT_RES=$PROT_RES HET_RES=$HET_RES NSOLUTE=$NSOLUTE TEMP=$TEMP CUT=$CUT BAROSTAT=$BAROSTAT TRAJ_PS=$TRAJ_PS SEG_NS=$SEG_NS PROD_PREFIX=$PROD_PREFIX"
if [ -f run_config.txt ] && [ "$(cat run_config.txt)" != "$SNAP" ] && [ "$ALLOW_CONFIG_CHANGE" != 1 ]; then
  echo "this run directory was started with another configuration:" >&2; echo "  was: $(cat run_config.txt)" >&2; echo "  now: $SNAP" >&2; echo "use a new directory, or ALLOW_CONFIG_CHANGE=1 if you know what you are doing" >&2; exit 1; fi
echo "$SNAP" > run_config.txt
# --- inputs: rendered from the templates of SYSTEM; stage list and stage properties are read from them
$PYTHON "$HELPERS_DIR/render_inputs.py" inputs
shopt -s nullglob
SETUP=(); PRODIN=""
for f in inputs/[0-9][0-9]_*.in; do b=$(basename "$f" .in); n=${b:0:2}
  if [ "$n" -lt "$((10#$PROD_PREFIX))" ]; then SETUP+=("$b"); elif [ "$n" -eq "$((10#$PROD_PREFIX))" ]; then PRODIN=$b; fi; done
[ "${#SETUP[@]}" -gt 0 ] && [ -n "$PRODIN" ] || { echo "templates of $SYSTEM do not give setup stages plus one ${PROD_PREFIX}_*.in stage" >&2; exit 1; }
PROD_STAGE=$PRODIN
if [ "$DRY_RUN" = 1 ]; then
  for f in inputs/[0-9][0-9]_*.in; do sed -E -i.bak 's/maxcyc=[0-9]+/maxcyc=20/; s/ncyc=[0-9]+/ncyc=10/; s/nstlim=[0-9]+/nstlim=20/; s/ntpr=[0-9]+/ntpr=10/; s/ntwr=[0-9]+/ntwr=20/; s/ntwx=[0-9]+/ntwx=10/' "$f"; rm -f "$f.bak"; done
  DENS_CHUNKS=1; echo "[dry ] every stage runs a few steps with the real engines; no stabilization check"; fi
STAGE=0
save_coords() { [ "$SAVE_COORDS" = 1 ] || return 0; mkdir -p coords; cp -f "$1.rst7" "coords/$1.rst7"
  command -v "$CPPTRAJ" >/dev/null 2>&1 || { echo "[warn] cpptraj not found ($CPPTRAJ): coords/$1.pdb not written" >&2; return 0; }
  local strip=""; [ -n "$PDB_MASK" ] && strip="strip !($PDB_MASK)"
  printf 'parm %s\ntrajin %s.rst7\n%s\ntrajout coords/%s.pdb pdb\nrun\nquit\n' "$MODEL_PRMTOP" "$1" "$strip" "$1" | "$CPPTRAJ" > "coords/$1.cpptraj.log" 2>&1 && rm -f "coords/$1.cpptraj.log" || echo "[warn] coords/$1.pdb failed, see coords/$1.cpptraj.log" >&2; }
BOXMSG="Periodic box dimensions have changed too much"
# sanity_check NAME CHECK_DENSITY(0|1): a stage whose box or energies blew up must not be marked done
sanity_check() {
  [ "$SANITY" = off ] && return 0
  local n; n=$(grep -c '\*\*\*\*' "$1.out" || true)
  if [ "${n:-0}" -gt 0 ]; then echo "$1: $n lines of $1.out contain overflowed fields (****): the box or the energies blew up (first one: $(grep -n -m1 '\*\*\*\*' "$1.out" | cut -c1-80)). Not marked as done; the restart was renamed $1.rst7.FAILED. SANITY=off overrides." >&2; return 1; fi
  if [ "$2" = 1 ]; then
    local r; r=$(awk '/A V E R A G E S/{exit} /Density/{d=$NF+0; if(min==""||d<min)min=d; if(max==""||d>max)max=d} END{if(min!="") printf "%s %s", min, max}' "$1.out")
    if [ -n "$r" ]; then
      echo "[info] $1: density over the run, min/max $r g/cc"
      awk -v r="$r" -v lo="$DENSITY_MIN" -v hi="$DENSITY_MAX" 'BEGIN{split(r,a," "); exit !(a[1]>=lo && a[2]<=hi)}' || { echo "$1: density left the window $DENSITY_MIN-$DENSITY_MAX g/cc (min/max $r): the box is not stable. Not marked as done; the restart was renamed $1.rst7.FAILED. Adjust DENSITY_MIN/DENSITY_MAX or SANITY=off to override." >&2; return 1; }
    fi
  fi
  return 0
}
# run NAME INPUTFILE COORD ENGINE [NSTLIM] [BOXRETRY 0|1] [SEED_OFFSET]    (restraint reference = the coordinates the stage starts from when the input has ntr=1)
run() {
  local name=$1 inp=$2 crd=$3 eng=$4 nst=${5:-} boxretry=${6:-0} soff=${7:-0}; STAGE=$((STAGE+1))
  if [ -f "$name.done" ]; then echo "[skip] $name"; return 0; fi
  local s; for s in $CPU_STAGES; do case "$name" in "$s"*) eng=$PMEMD_CPU;; esac; done
  local sedx="s/ig=-1/ig=$((REP*100000+soff+STAGE))/"; [ -n "$nst" ] && sedx="$sedx; s/nstlim=[0-9]+/nstlim=$nst/"
  sed -E "$sedx" "$inp" > "$name.mdin"
  local try=0 rc opt
  while :; do
    opt=""; grep -qE '(^|[ ,])ntr=1' "$name.mdin" && opt="-ref $crd"
    grep -qE 'imin=0' "$name.mdin" && opt="$opt -x $name.nc"
    echo "[run ] $name  ($(date '+%F %T'))  engine: $eng  start: $crd"
    rc=0; $eng -O -i "$name.mdin" -o "$name.out" -p "$MODEL_PRMTOP" -c "$crd" -r "$name.rst7" $opt -inf "$name.mdinfo" > "$name.log" 2>&1 &
    local pid=$!
    if [ "$SANITY" != off ] && grep -qE 'imin=0' "$name.mdin"; then      # watchdog: stop an MD stage as soon as fields overflow (box/energy blow-up), instead of after hours
      local waited=0
      while kill -0 "$pid" 2>/dev/null; do
        sleep 1; waited=$((waited+1))
        if [ "$waited" -ge "$WATCH_SEC" ]; then waited=0
          if [ -s "$name.out" ] && grep -q '\*\*\*\*' "$name.out"; then echo "[watch] $name: overflowed fields (****) in $name.out: stopping the engine" >&2; kill "$pid" 2>/dev/null || true; break; fi; fi
      done
    fi
    wait "$pid" || rc=$?
    if grep -qs "$BOXMSG" "$name.log" "$name.out"; then
      if [ "$boxretry" != 1 ] || [ "$try" -ge "$MAX_BOX_RESTARTS" ]; then echo "$name: pmemd stopped with '$BOXMSG' (restarts used: $try). See $name.log; options: raise MAX_BOX_RESTARTS or run the stage on the CPU (CPU_STAGES=\"${name%_[0-9][0-9][0-9]}\")." >&2; exit 1; fi
      [ -s "$name.rst7" ] && [ "$name.rst7" -nt "$name.mdin" ] || { echo "$name: box-change stop before the first restart was written; run this stage on the CPU: CPU_STAGES=\"${name%_[0-9][0-9][0-9]}\"" >&2; exit 1; }
      try=$((try+1)); mv -f "$name.rst7" "$name.boxrestart$try.rst7"; crd="$name.boxrestart$try.rst7"; echo "[box ] $name: box changed too much for the GPU grid; restart $try of $MAX_BOX_RESTARTS from $crd (the stage is re-run in full)"; continue; fi
    [ "$rc" -eq 0 ] || { echo "$name: engine exited with status $rc; last lines of $name.log:" >&2; tail -n 15 "$name.log" >&2; echo "--- last lines of $name.out:" >&2; tail -n 30 "$name.out" 2>/dev/null >&2 || true; exit 1; }
    break
  done
  [ -s "$name.rst7" ] || { echo "$name: no restart written" >&2; exit 1; }
  if grep -v "MC Barostat" "$name.out" | grep -qE "[^A-Za-z]NaN[^A-Za-z]|vlimit exceeded"; then echo "$name: numerical problem in $name.out" >&2; exit 1; fi
  if grep -qE 'imin=0' "$name.mdin"; then
    local dc=0; case "$name" in "$PROD_STAGE"*|"$GAMD_EQUIL"*|"$GAMD_PROD"*) dc=1;; esac
    sanity_check "$name" "$dc" || { mv -f "$name.rst7" "$name.rst7.FAILED"; exit 1; }
  fi
  LASTRST=$name.rst7; return 0
}
finish() { save_coords "$1"; touch "$1.done"; }
## ---- setup stages (all templates with a prefix below PROD_PREFIX, in name order) ----
prev=$MODEL_INPCRD; first=1
for st in "${SETUP[@]}"; do
  eng=$PMEMD_GPU; [ "$first" = 1 ] && eng=$PMEMD_CPU; first=0
  npt=0; grep -qE 'ntp=[123]' "inputs/$st.in" && npt=1
  chunked=0; for sfx in ${CHUNKED_STAGES//,/ }; do case "$st" in *_"$sfx") chunked=1;; esac; done
  if [ "$chunked" = 1 ]; then
    for i in $(seq 1 "$DENS_CHUNKS"); do n=$(printf "%s_%03d" "$st" "$i"); run "$n" "inputs/$st.in" "$prev" "$eng" "" "$npt"; [ -f "$n.done" ] || finish "$n"; prev=$n.rst7; done
  else run "$st" "inputs/$st.in" "$prev" "$eng" "" "$npt"; [ -f "$st.done" ] || finish "$st"; prev=$st.rst7; fi
done
SETUP_END=$prev; STAGE_BASE=$STAGE
## ---- unrestrained equilibration (PROD_STAGE), segments of SEG_NS; 500,000 steps per ns at 2 fs ----
DT=$(grep -oE '(^|[ ,])dt=[0-9.]+' "inputs/$PROD_STAGE.in" | head -1 | sed -E 's/.*=//'); STEPS_NS=$(awk -v d="$DT" 'BEGIN{printf "%d", 1000/d}')
run_prod() {   # run_prod TOTAL_NS
  local left=$1 i=1 ns n prev=$SETUP_END; STAGE=$STAGE_BASE
  if [ "$DRY_RUN" = 1 ]; then n=$(printf "%s_%03d" "$PROD_STAGE" 1); run "$n" "inputs/$PROD_STAGE.in" "$prev" "$PMEMD_GPU" 20; [ -f "$n.done" ] || finish "$n"; LAST_PROD=$n.rst7; return 0; fi
  while [ "$left" -gt 0 ]; do
    ns=$(( left < SEG_NS ? left : SEG_NS )); n=$(printf "%s_%03d" "$PROD_STAGE" "$i")
    run "$n" "inputs/$PROD_STAGE.in" "$prev" "$PMEMD_GPU" $((ns*STEPS_NS)); [ -f "$n.done" ] || finish "$n"
    prev=$n.rst7; left=$((left-ns)); i=$((i+1)); done
  LAST_PROD=$prev
}
run_prod "$PROD_NS"
## ---- stabilization check (automatic): evaluates the end of the equilibration stage; the GaMD part only starts when it passes ----
gate() {
  [ "$DRY_RUN" = 1 ] && { echo "[gate] skipped (dry run)"; return 0; }
  [ "$GATE" = off ] && { echo "[gate] disabled (GATE=off)"; return 0; }
  local rc=0; $PYTHON "$HELPERS_DIR/check_equil.py" --glob "${PROD_STAGE}_[0-9][0-9][0-9].out" --window-ns "$GATE_WINDOW_NS" --blocks "$GATE_BLOCKS" --temp "$TEMP" --out "$PROD_STAGE.equil_check.txt" || rc=$?
  return $rc
}
while :; do
  rc=0; gate || rc=$?
  [ "$rc" -eq 0 ] && break
  if [ "$rc" -eq 1 ]; then
    have=$(ls ${PROD_STAGE}_[0-9][0-9][0-9].done 2>/dev/null | wc -l); target=$(( have*SEG_NS > PROD_NS ? have*SEG_NS : PROD_NS ))
    if [ $(( target + SEG_NS - PROD_NS )) -le "$GATE_EXTEND_NS" ]; then echo "[gate] FAILED: extending ${PROD_STAGE} by $SEG_NS ns (allowed extra: $GATE_EXTEND_NS ns)"; run_prod $(( target + SEG_NS )); continue; fi
    echo "[gate] FAILED: the system is not stabilized (see $PROD_STAGE.equil_check.txt). GaMD was NOT started. Options: PROD_NS=<longer> (continues from the last segment), GATE_EXTEND_NS=<ns> to extend automatically, or GATE=off to override." >&2; exit 3
  fi
  echo "[gate] the check could not be evaluated (exit $rc): not enough data or unreadable .out files; see the message above" >&2; exit 3
done
[ "$DRY_RUN" = 1 ] || echo "[gate] PASSED ($PROD_STAGE.equil_check.txt)"
[ "$GAMD" = 1 ] || { echo "GAMD=0: finished after the stabilization check: $(date '+%F %T')"; exit 0; }
## ---- GaMD: equilibration (cMD statistics + boost equilibration, one run) and production in segments, 2 fs, same topology ----
$PYTHON "$HELPERS_DIR/gamd_inputs.py" --like "inputs/$PROD_STAGE.in" --parm "$MODEL_PRMTOP" --outdir inputs --mode "$GAMD_MODE" --sigma0P "$GAMD_SIGMA0P" --sigma0D "$GAMD_SIGMA0D" --iE "$GAMD_IE" \
  --cmd-aves "$GAMD_CMD_AVES" --eb-aves "$GAMD_EB_AVES" --prep-aves "$GAMD_PREP_AVES" --traj-ps "$TRAJ_PS" --equil-name "$GAMD_EQUIL" --prod-name "$GAMD_PROD" --ensemble "$GAMD_ENSEMBLE"
NTAVE=$(grep -oE '(^|[ ,])ntave=[0-9]+' "inputs/$GAMD_EQUIL.in" | head -1 | sed -E 's/.*=//')
EQ_IN=inputs/$GAMD_EQUIL.in; PR_IN=inputs/$GAMD_PROD.in
if [ "$DRY_RUN" = 1 ]; then
  sed -E 's/ntcmd=[0-9]+/ntcmd=40/; s/nteb=[0-9]+/nteb=40/; s/ntave=[0-9]+/ntave=20/; s/ntcmdprep=[0-9]+/ntcmdprep=20/; s/ntebprep=[0-9]+/ntebprep=20/; s/nstlim=[0-9]+/nstlim=80/; s/ntpr=[0-9]+/ntpr=10/; s/ntwx=[0-9]+/ntwx=10/; s/ntwr=[0-9]+/ntwr=80/' "inputs/$GAMD_EQUIL.in" > inputs/dry_equil.in
  sed -E 's/ntave=[0-9]+/ntave=20/; s/nstlim=[0-9]+/nstlim=40/; s/ntpr=[0-9]+/ntpr=10/; s/ntwx=[0-9]+/ntwx=10/; s/ntwr=[0-9]+/ntwr=40/' "inputs/$GAMD_PROD.in" > inputs/dry_prod.in
  EQ_IN=inputs/dry_equil.in; PR_IN=inputs/dry_prod.in; NTAVE=20; echo "[dry ] GaMD: 80-step equilibration (ntave 20) + 40-step production"; fi
GSTART=${GAMD_START:-$LAST_PROD}; [ -s "$GSTART" ] || { echo "GaMD start file not found: $GSTART" >&2; exit 1; }; echo "[info] GaMD start: $GSTART"
gamd_run() {   # gamd_run NAME INPUT COORD [NSTLIM]: pmemd writes gamd.log in the working directory; keep one per stage
  rm -f gamd.log; run "$1" "$2" "$3" "$PMEMD_GPU" "${4:-}" 0 9000
  if [ ! -f "$1.done" ]; then if [ -s gamd.log ]; then mv -f gamd.log "$1.gamd.log"; else echo "[warn] $1: no gamd.log written (is GaMD active?)" >&2; fi; finish "$1"; fi
}
FROZEN=$GAMD_EQUIL.gamd-restart.dat
[ -f "$GAMD_EQUIL.done" ] || rm -f gamd-restart.dat "$FROZEN"
gamd_run "$GAMD_EQUIL" "$EQ_IN" "$GSTART"
if [ -s gamd-restart.dat ] && [ ! -s "$FROZEN" ]; then cp -f gamd-restart.dat "$FROZEN"; fi
[ -s "$FROZEN" ] || { echo "$GAMD_EQUIL: gamd-restart.dat was not written (check $GAMD_EQUIL.out/.log; the irest_gamd=0 run must reach its last step)" >&2; exit 1; }
SEGSTEPS=$(awk -v ns="$SEG_NS" -v d="$DT" -v a="$NTAVE" 'BEGIN{s=int(ns*1000/d); r=int(s/a)*a; if(r<a) r=a; print r}')
TOTSTEPS=$(awk -v ns="$GAMD_PROD_NS" -v d="$DT" -v a="$NTAVE" 'BEGIN{t=ns*1000/d; n=int(t/a); if(n*a<t) n++; print n*a}')
[ "$DRY_RUN" = 1 ] && { SEGSTEPS=40; TOTSTEPS=40; }
echo "[info] GaMD production: $TOTSTEPS steps = $(awk -v s=$TOTSTEPS -v d=$DT 'BEGIN{printf "%.2f", s*d/1000}') ns in segments of up to $SEGSTEPS steps; every segment length is a multiple of ntave"
prevg=$GAMD_EQUIL.rst7; left=$TOTSTEPS; i=1
while [ "$left" -gt 0 ]; do
  nst=$(( left < SEGSTEPS ? left : SEGSTEPS )); n=$(printf "%s_%03d" "$GAMD_PROD" "$i")
  if [ ! -f "$n.done" ]; then
    cp -f "$FROZEN" gamd-restart.dat                       # identical boost parameters in every segment
    gamd_run "$n" "$PR_IN" "$prevg" "$nst"
    if ! cmp -s gamd-restart.dat "$FROZEN"; then cp -f gamd-restart.dat "$n.gamd-restart.dat"; echo "[info] $n: pmemd rewrote gamd-restart.dat (copy: $n.gamd-restart.dat); the frozen equilibration file is used for the next segment"; fi
  else STAGE=$((STAGE+1)); echo "[skip] $n"; fi
  prevg=$n.rst7; left=$((left-nst)); i=$((i+1))
done
[ "$DRY_RUN" = 1 ] && echo "[dry ] OK: all stages ran. Look at $GAMD_EQUIL.gamd.log (column layout, needed by gamd_reweight.py prep) and the first lines of $GAMD_EQUIL.out"
echo "all stages finished: $(date '+%F %T')"
