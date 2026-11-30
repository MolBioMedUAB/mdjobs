#!/bin/bash
# GROMACS pipeline: minimisation -> heating -> NPT equilibration -> OPES-explore on helix alpha2 (CV residues FIRST-LAST, default 172-198).
# Runs in the CURRENT directory (the SLURM wrapper makes it $SCRATCH). Every stage is skipped when its .gro exists, and
# production resumes from prod.cpt + State.data, so the same command can be repeated.
set -euo pipefail

# ------------------------------------------------------------------ settings (export to override)
T=${T:-310}                       # K
PROD_NS=${PROD_NS:-200}           # production length, ns (4 fs steps)
UNB_NS=${UNB_NS:-50}              # unbiased NVT run with PLUMED printing the CV (no bias) before OPES; 0 = skip
HEAT_PS=${HEAT_PS:-100}           # NVT heating 10 K -> T (80 % ramp, 20 % hold), restrained, 2 fs
DENS_PS=${DENS_PS:-500}           # NPT, heavy-atom restraints, 2 fs
CA_PS=${CA_PS:-1000}              # NPT, CA + Fe/WT1/Ca2+ restraints, 2 fs
EQUIL_NS=${EQUIL_NS:-5}           # NPT, unrestrained, 4 fs
EM1_STEPS=${EM1_STEPS:-3000}
EM2_STEPS=${EM2_STEPS:-10000}
SAVE_PS=${SAVE_PS:-20}            # solute-only xtc interval
BARRIER=${BARRIER:-50}            # kJ/mol, OPES BARRIER (a guess, see README)
FIRST=${FIRST:-172}; LAST=${LAST:-198}   # residues of the BIASED ALPHARMSD helicity CV (default: whole helix alpha2)
MONITOR_RANGES=${MONITOR_RANGES:-}       # extra helicity CVs that are only printed to COLVAR, e.g. MONITOR_RANGES="172-198 191-198"
FIRST2=${FIRST2:-0}; LAST2=${LAST2:-0}      # optional second BIASED helicity CV (2D OPES), e.g. FIRST2=185 LAST2=193; 0 = off
PREPROD=${PREPROD:-auto}               # auto: skip the stages whose .gro exists (default) | 0: skip ALL pre-production stages (minimisation .. unbiased) and start production from $START.gro/$START.cpt | 1: run/continue them
START=${START:-unbiased}                # PREPROD=0 only: prefix of the start files (unbiased -> unbiased.gro + unbiased.cpt; equil -> equil.gro + equil.cpt)
SEED=${SEED:--1}                     # ld-seed of the production run (replicas: give each its own); -1 = random
MONITOR_WINDOWS=${MONITOR_WINDOWS:-}     # print every six-residue helicity window of this residue range to windows.dat, e.g. MONITOR_WINDOWS=172-198 (22 columns)
CVOPTS=(--first "$FIRST" --last "$LAST" --first2 "$FIRST2" --last2 "$LAST2" --monitor-ranges "$MONITOR_RANGES" --monitor-windows "$MONITOR_WINDOWS")
MAXH=${MAXH:-23.3}                # wall-time budget of the WHOLE job in hours (keep it below #SBATCH --time; leaves time for the final copy)
T_START=$(date +%s)               # job start: every mdrun gets only the part of MAXH that is left (-maxh is per mdrun call)
MAXWARN=${MAXWARN:-0}             # extra grompp warnings tolerated ON TOP of the known net-charge one
ALLOW_NETCHARGE=${ALLOW_NETCHARGE:-1}   # the build has a net charge of -0.1586 e (MCPB mol2 charges): grompp warns about Ewald + net charge
TOP=${TOP:-alox5.top}; NDX=${NDX:-alox5.ndx}; GRO0=${GRO0:-alox5.gro}
OMP=${SLURM_CPUS_PER_TASK:-${OMP_NUM_THREADS:-8}}
# PLUMED OpenMP threads: with the GROMACS thread count (8-32) the ALPHARMSD CV made mdrun ~160x slower (0.7 vs 111 ns/day measured
# on this system); one PLUMED thread costs nothing measurable (3.12 vs 3.06 ms/step). Override only after a timing test.
export PLUMED_NUM_THREADS=${PLUMED_NUM_THREADS:-1}

GMX=${GMX:-$(command -v gmx || command -v gmx_mpi || true)}
[[ -n "$GMX" ]] || { echo "ERROR: no gmx/gmx_mpi in PATH (module load gromacs/2026.1 ?)"; exit 1; }
if [[ "$(basename "$GMX")" == *mpi* ]]; then PAR="-ntomp $OMP"; else PAR="-ntmpi 1 -ntomp $OMP"; fi
MPIRUN=${MPIRUN:-}                              # e.g. MPIRUN="srun -n 1" if gmx_mpi cannot start as a single process
gmxrun() { $MPIRUN "$GMX" "$@"; }
GPU_FLAGS=${GPU_FLAGS--nb gpu -pme gpu}        # export GPU_FLAGS="" for a CPU-only node
echo "$(date +%T) gromacs: $GMX | threads $OMP | md flags: $PAR $GPU_FLAGS"
echo "settings: T=$T PROD_NS=$PROD_NS UNB_NS=$UNB_NS BARRIER=$BARRIER FIRST=$FIRST LAST=$LAST FIRST2=$FIRST2 LAST2=$LAST2 MONITOR_RANGES=\"$MONITOR_RANGES\" MONITOR_WINDOWS=\"$MONITOR_WINDOWS\" PREPROD=$PREPROD START=$START SEED=$SEED MAXH=$MAXH SAVE_PS=$SAVE_PS PLUMED_NUM_THREADS=$PLUMED_NUM_THREADS"

# ---- preflight: can this gmx start at all? (typical failure: system libstdc++ older than the one the module was built with)
preflight() {
  local out; out=$(gmxrun --version 2>&1) && { echo "$out" | grep -iE 'GROMACS version|Precision|MPI library|GPU support|PLUMED' | head -8; return 0; }
  echo "$out" | head -5
  if echo "$out" | grep -q 'GLIBCXX\|CXXABI'; then
    echo "-> the C++ runtime found at run time is too old for this GROMACS build; looking for a newer libstdc++.so.6 ..."
    local roots=${LIBSEARCH:-/prod /opt /apps /usr/local /software} c
    for c in $(find $roots -maxdepth 6 -name 'libstdc++.so.6' 2>/dev/null); do
      if grep -q 'GLIBCXX_3.4.32' "$c" 2>/dev/null; then
        export LD_LIBRARY_PATH="$(dirname "$c")${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
        echo "-> trying LD_LIBRARY_PATH += $(dirname "$c")"
        if out=$(gmxrun --version 2>&1); then
          echo "-> OK. To make this permanent load the matching compiler module (e.g. MODULES_EXTRA=\"gcc/13.3.0\") instead."
          echo "$out" | grep -iE 'GROMACS version|MPI library|GPU support' | head -4; return 0
        fi
      fi
    done
  fi
  echo "ERROR: $GMX does not start. Load the modules it was built with (the path shows gcc 13.3.0, cuda 12.4.1, openmpi 5.0.3):"
  echo "       module spider gromacs/2026.1   |   MODULES_EXTRA=\"gcc/13.3.0 cuda/12.4.1 openmpi/5.0.3\" sbatch run_opes_gmx.slurm"
  exit 1
}
preflight

grompp_checked() {   # run grompp, accept ONLY the known net-charge warning (+ MAXWARN others), fail on anything else
  local log="grompp_check_$$.log"
  if ! gmxrun grompp "$@" -maxwarn 999 > "$log" 2>&1; then cat "$log"; rm -f "$log"; return 1; fi
  grep -E '^(NOTE|WARNING) [0-9]+|net charge|non-zero total charge' "$log" | head -12
  local nw nq allowed
  nw=$(grep -c '^WARNING [0-9]' "$log" || true); nq=$(grep -c 'Ewald electrostatics in a system with net charge' "$log" || true)
  allowed=$MAXWARN; [[ $ALLOW_NETCHARGE == 1 ]] && allowed=$((allowed + nq))
  if (( nw > allowed )); then
    echo "ERROR: grompp gave $nw warnings, $allowed accepted (net-charge warnings: $nq). Full output:"; cat "$log"; rm -f "$log"; return 1
  fi
  (( nq > 0 )) && echo "grompp: accepted the known net-charge warning (system charge -0.1586 e, from the MCPB charges)"
  rm -f "$log"
}
maxh_left() {   # hours left of the job budget, at least 0.1 h so that a stage near the limit stops cleanly and the job is resubmitted
  awk -v m="$MAXH" -v s="$T_START" -v n="$(date +%s)" 'BEGIN{r=m-(n-s)/3600; if (r<0.1) r=0.1; printf "%.3f", r}'
}
steps() { awk -v ps="$1" -v dt="$2" 'BEGIN{printf "%d", ps/dt + 0.5}'; }
fill() {   # fill the @TOKENS@ of mdp/$1.mdp
  sed -e "s/@T@/$T/g" -e "s/@EM1_STEPS@/$EM1_STEPS/g" -e "s/@EM2_STEPS@/$EM2_STEPS/g" \
      -e "s/@HEAT_STEPS@/$(steps "$HEAT_PS" 0.002)/g" -e "s/@HEAT_PS@/$HEAT_PS/g" \
      -e "s/@HEAT_RAMP_PS@/$(awk -v p="$HEAT_PS" 'BEGIN{printf "%g", 0.8*p}')/g" \
      -e "s/@DENS_STEPS@/$(steps "$DENS_PS" 0.002)/g" -e "s/@CA_STEPS@/$(steps "$CA_PS" 0.002)/g" \
      -e "s/@EQUIL_STEPS@/$(steps "$(awk -v n="$EQUIL_NS" 'BEGIN{print n*1000}')" 0.004)/g" -e "s/@PROD_STEPS@/$(steps "$(awk -v n="$PROD_NS" 'BEGIN{print n*1000}')" 0.004)/g" \
      -e "s/@UNB_STEPS@/$(steps "$(awk -v n="$UNB_NS" 'BEGIN{print n*1000}')" 0.004)/g" -e "s/@XTC_STRIDE@/$(steps "$SAVE_PS" 0.004)/g" "mdp/$1.mdp" > "$1.mdp"
}
fe() { python3 fe_report.py "$1" 2>/dev/null || true; }

stage() {   # stage NAME PREV.gro [PREV.cpt|-] [md|em]
  local name=$1 prev=$2 cpt=${3:--} kind=${4:-md}
  if [[ -f $name.gro ]]; then echo "$(date +%T) stage $name: $name.gro exists, skipping"; return; fi
  echo "$(date +%T) ===== stage $name ====="
  fill "$name"
  if [[ ! -f $name.tpr ]]; then
    local t=(); [[ $cpt != "-" ]] && t=(-t "$cpt")
    grompp_checked -f "$name.mdp" -c "$prev" -r "$prev" ${t[@]+"${t[@]}"} -p "$TOP" -n "$NDX" -o "$name.tpr"
  fi
  local cpi=(); [[ -f $name.cpt ]] && cpi=(-cpi "$name.cpt" -append)
  if [[ $kind == em ]]; then gmxrun mdrun -s "$name.tpr" -deffnm "$name" ${cpi[@]+"${cpi[@]}"} $PAR
  else gmxrun mdrun -s "$name.tpr" -deffnm "$name" -cpt 15 ${cpi[@]+"${cpi[@]}"} $PAR $GPU_FLAGS; fi
  [[ -f $name.gro ]] || { echo "ERROR: stage $name produced no $name.gro"; exit 1; }
  fe "$name.gro"
}

pick_variant() {   # pick_variant TPR : try the PLUMED naming variants with a 2-step mdrun; writes plumed_variant.txt
  local tpr=$1
  mkdir -p ptest; rm -f ptest/COLVAR
  for gly in HA1 HA2; do for arg in helix.lessthan helix; do
    python3 make_plumed.py --gro "$GRO0" --outdir ptest --gly "$gly" --cvarg "$arg" --barrier "$BARRIER" \
        --temperature "$T" --flush 1
    cp "$tpr" ptest/ptest.tpr
    if (cd ptest && rm -f COLVAR Kernels.data State.data && \
        gmxrun mdrun -s ptest.tpr -deffnm ptest -nsteps 2 -plumed plumed.dat -ntomp 4 $( [[ "$(basename "$GMX")" == *mpi* ]] || echo "-ntmpi 1" ) -nb cpu -pme cpu) > ptest/log_${gly}_${arg}.txt 2>&1 \
        && [[ -s ptest/COLVAR ]]; then
      echo "PLUMED input accepted: Gly H name $gly, CV argument $arg"
      echo "start structure COLVAR:"; cat ptest/COLVAR | head -3
      echo "$gly $arg" > plumed_variant.txt; return 0
    fi
    echo "  variant $gly / $arg rejected (see ptest/log_${gly}_${arg}.txt)"
  done; done
  echo "ERROR: PLUMED rejected every variant. Last log:"; tail -20 ptest/log_*.txt | tail -40
  echo "Check that this GROMACS build has PLUMED support: $GMX mdrun -h | grep -i plumed"; exit 1
}

unbiased() {   # unbiased NVT run (4 fs) from equil; PLUMED only prints the CV. Production then starts from its last frame.
  [[ "$UNB_NS" == 0 ]] && return 0
  if [[ -f unbiased.gro ]]; then echo "$(date +%T) stage unbiased: unbiased.gro exists, skipping"; return 0; fi
  echo "$(date +%T) ===== stage unbiased (${UNB_NS} ns, PLUMED monitor only, no bias) ====="
  [[ "$(gmxrun --version 2>&1 || true)" == *"lumed support:"*enabled* ]] || { echo "ERROR: this GROMACS build has no -plumed option"; exit 1; }
  fill unbiased
  [[ -f unbiased.tpr ]] || grompp_checked -f unbiased.mdp -c equil.gro -t equil.cpt -p "$TOP" -n "$NDX" -o unbiased.tpr
  local cpi=() restart=() gly arg before after
  if [[ -f unbiased.cpt && -f plumed_variant.txt ]]; then
    read -r gly arg < plumed_variant.txt; restart=(--restart); cpi=(-cpi unbiased.cpt -append)
    echo "RESUMING unbiased run (Gly H $gly, CV $arg)"
  else
    pick_variant unbiased.tpr; read -r gly arg < plumed_variant.txt; rm -f unbiased_colvar.dat
  fi
  python3 make_plumed.py --gro "$GRO0" --outdir . --gly "$gly" --cvarg "$arg" "${CVOPTS[@]}" --monitor --state-stride 5000 ${restart[@]+"${restart[@]}"}
  before=$(grep -c "Run time exceeded" unbiased.log 2>/dev/null || true); before=${before:-0}
  gmxrun mdrun -s unbiased.tpr -deffnm unbiased -plumed plumed.dat -cpt 15 -maxh "$(maxh_left)" ${cpi[@]+"${cpi[@]}"} $PAR $GPU_FLAGS
  after=$(grep -c "Run time exceeded" unbiased.log 2>/dev/null || true); after=${after:-0}
  if (( after > before )); then echo "$(date +%T) wall-time limit reached in the unbiased stage: resubmit to continue"; return 3; fi
  fe unbiased.gro
}

prod() {
  [[ -f .prod_done ]] && { echo "production already finished (.prod_done)"; return 0; }
  echo "$(date +%T) ===== production (OPES-explore) ====="
  [[ "$(gmxrun --version 2>&1 || true)" == *"lumed support:"*enabled* ]] || { echo "ERROR: this GROMACS build has no -plumed option"; exit 1; }
  fill prod
  # SEED (default -1 = GROMACS picks a random one): ld-seed of the Langevin (sd) integrator, written into prod.tpr at its creation only
  if [[ "${SEED:--1}" != -1 && ! -f prod.tpr ]]; then
    if grep -qiE '^ld[-_]seed' prod.mdp; then sed -E "s/^ld[-_]seed.*/ld-seed = $SEED/I" prod.mdp > prod.mdp.tmp && mv prod.mdp.tmp prod.mdp
    else echo "ld-seed                  = $SEED" >> prod.mdp; fi
    echo "production: ld-seed = $SEED"
  fi
  local from=equil; [[ -f unbiased.gro && -f unbiased.cpt ]] && from=unbiased
  [[ "$PREPROD" == 0 ]] && from=$START
  echo "production starts from $from.gro"
  [[ -f prod.tpr ]] || grompp_checked -f prod.mdp -c "$from.gro" -t "$from.cpt" -p "$TOP" -n "$NDX" -o prod.tpr
  local cpi=() restart=()
  if [[ -f prod.cpt && -f State.data && -f plumed_variant.txt ]]; then
    read -r gly arg < plumed_variant.txt; restart=(--restart); cpi=(-cpi prod.cpt -append)
    echo "RESUMING production (Gly H $gly, CV $arg)"
  else
    [[ -f plumed_variant.txt ]] || pick_variant prod.tpr
    read -r gly arg < plumed_variant.txt
    rm -f COLVAR Kernels.data State.data
  fi
  python3 make_plumed.py --gro "$GRO0" --outdir . --gly "$gly" --cvarg "$arg" "${CVOPTS[@]}" --barrier "$BARRIER" \
      --temperature "$T" --state-stride 5000 ${restart[@]+"${restart[@]}"}
  local before after
  before=$(grep -c "Run time exceeded" prod.log 2>/dev/null || true); before=${before:-0}
  gmxrun mdrun -s prod.tpr -deffnm prod -plumed plumed.dat -cpt 15 -maxh "$(maxh_left)" ${cpi[@]+"${cpi[@]}"} $PAR $GPU_FLAGS
  after=$(grep -c "Run time exceeded" prod.log 2>/dev/null || true); after=${after:-0}
  if (( after > before )); then
    echo "$(date +%T) wall-time limit reached: checkpoint written, resubmit the same job to continue"
    return 3
  fi
  touch .prod_done; fe prod.gro; echo "$(date +%T) production finished"
}

if [[ "$PREPROD" == 0 ]]; then
  [[ -f $START.gro && -f $START.cpt ]] || { echo "ERROR: PREPROD=0 needs $START.gro and $START.cpt in this folder (from an earlier run); START=<prefix> selects other files"; exit 1; }
  echo "$(date +%T) PREPROD=0: skipping minimisation, equilibration and unbiased stages; production starts from $START.gro + $START.cpt"
elif [[ -f unbiased.gro && -f unbiased.cpt && ! -f equil.gro ]]; then
  echo "$(date +%T) unbiased.gro + unbiased.cpt present (copied from another run): skipping minimisation/equilibration/unbiased stages"
else
  stage em1     "$GRO0"      -          em
  stage em2     em1.gro      -          em
  stage heat    em2.gro      -          md
  stage density heat.gro     heat.cpt   md
  stage calpha  density.gro  density.cpt md
  stage equil   calpha.gro   calpha.cpt md
  unbiased || exit $?
fi
prod
