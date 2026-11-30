#!/bin/bash
# Creates ONE new run folder (one replica) for an OPES run that starts from the unbiased end state of an existing run.
# Nothing in the source folder is changed and nothing is submitted. Each replica has its own folder BASE/rep<REP>,
# its own seed, and can be created and submitted at any time.
#
# Settings come from the environment or from a config file (default ./setup_helix_cv_run.conf, or CONF=path), e.g.
#     SRC=/path/to/folder_with_unbiased.gro_unbiased.cpt_plumed_variant.txt_alox5.top...
#     BASE=/path/to/parent_folder_of_the_replicas     # replicas go to $BASE/rep1, $BASE/rep2, ...
#     REP=2                                           # replica number (any integer >= 1)
#     MODE=2d                                         # 2d = CV1 FIRST-LAST + CV2 FIRST2-LAST2 | 1d = one CV over FIRST-LAST
#     FIRST=172 LAST=180 FIRST2=185 LAST2=193         # biased CV residues (1d: FIRST2/LAST2 unused)
#     MONITOR_RANGES="172-198 176-189"  MONITOR_WINDOWS=172-198   # printed only, never biased
#     BARRIER=100
# Put the UPDATED make_plumed.py, run_opes_gmx.sh and run_opes_gmx.slurm next to this script (or set SCRIPTS=dir).
# Do NOT copy updated scripts into a folder whose job is still running (bash reads a running script lazily).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
CONF=${CONF:-$HERE/setup_helix_cv_run.conf}
if [[ -f $CONF ]]; then
  # variables already set in the environment win over the config file
  while IFS= read -r line; do
    [[ $line =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
    k=${BASH_REMATCH[1]}; [[ -n ${!k+x} ]] || eval "$line"
  done < "$CONF"
fi
: "${SRC:?set SRC (folder with the finished unbiased stage), in the environment or in $CONF}"
: "${BASE:?set BASE (parent folder of the replicas), in the environment or in $CONF}"
MODE=${MODE:-2d}; REP=${REP:-1}; BARRIER=${BARRIER:-100}; SCRIPTS=${SCRIPTS:-$HERE}
MONITOR_RANGES=${MONITOR_RANGES:-}; MONITOR_WINDOWS=${MONITOR_WINDOWS:-}
[[ $MODE == 2d || $MODE == 1d ]] || { echo "MODE must be 2d or 1d"; exit 1; }
[[ $REP =~ ^[0-9]+$ && $REP -ge 1 ]] || { echo "REP must be an integer >= 1"; exit 1; }
if [[ $MODE == 2d ]]; then
  : "${FIRST:?set FIRST/LAST/FIRST2/LAST2 for MODE=2d}" "${LAST:?}" "${FIRST2:?}" "${LAST2:?}"
else
  : "${FIRST:?set FIRST/LAST for MODE=1d}" "${LAST:?}"; FIRST2=0; LAST2=0
fi
SEED=${SEED:-$((REP * 100000 + 1))}          # different, reproducible Langevin seed per replica
NEW=${NEW:-$BASE/rep$REP}
for f in alox5.top alox5.gro alox5.ndx fe_report.py unbiased.gro unbiased.cpt plumed_variant.txt; do
  [[ -f $SRC/$f ]] || { echo "missing $SRC/$f"; exit 1; }; done
[[ -d $SRC/mdp ]] || { echo "missing $SRC/mdp"; exit 1; }
for f in make_plumed.py run_opes_gmx.sh run_opes_gmx.slurm; do
  [[ -f $SCRIPTS/$f ]] || { echo "put the updated $f in $SCRIPTS"; exit 1; }; done
grep -q monitor-windows "$SCRIPTS/make_plumed.py" || { echo "$SCRIPTS/make_plumed.py is an old version (no --monitor-windows)"; exit 1; }
grep -q 'SEED' "$SCRIPTS/run_opes_gmx.sh" || { echo "$SCRIPTS/run_opes_gmx.sh is an old version (no SEED)"; exit 1; }
[[ ! -e $NEW ]] || { echo "$NEW already exists, not touching it"; exit 1; }
mkdir -p "$NEW"
cp -p "$SRC"/alox5.top "$SRC"/alox5.gro "$SRC"/alox5.ndx "$SRC"/fe_report.py "$SRC"/unbiased.gro "$SRC"/unbiased.cpt "$SRC"/plumed_variant.txt "$NEW"/
cp -rp "$SRC"/mdp "$NEW"/
cp -p "$SCRIPTS"/make_plumed.py "$SCRIPTS"/run_opes_gmx.sh "$SCRIPTS"/run_opes_gmx.slurm "$NEW"/
CVENV="FIRST=$FIRST LAST=$LAST"
[[ $MODE == 2d ]] && CVENV+=" FIRST2=$FIRST2 LAST2=$LAST2"
[[ -n $MONITOR_RANGES ]] && CVENV+=" MONITOR_RANGES=\"$MONITOR_RANGES\""
[[ -n $MONITOR_WINDOWS ]] && CVENV+=" MONITOR_WINDOWS=$MONITOR_WINDOWS"
GMXV=${GMX:-<path to gmx_mpi>}; PLK=${PLUMED_KERNEL:-<path to libplumedKernel.so>}
CMD="MAXH=${MAXH:-8000} PREPROD=0 BARRIER=$BARRIER SEED=$SEED $CVENV GMX=$GMXV PLUMED_KERNEL=$PLK RESULTS_TO=${RESULTS_TO:-home} sbatch --job-name=alox5_${MODE}_rep$REP run_opes_gmx.slurm"
{ echo "replica $REP, mode $MODE, created $(date '+%F %T') from $SRC"; echo "cd $NEW"; echo "$CMD"; } > "$NEW/replica_info.txt"
echo "created $NEW"; ls "$NEW"
echo; echo "submit with (BARRIER is your choice; the same line is saved in $NEW/replica_info.txt):"
echo "  cd $NEW"; echo "  $CMD"
echo "Resubmitting after a stop needs the same FIRST/LAST/FIRST2/LAST2/BARRIER (SEED only matters when prod.tpr is first made)."
