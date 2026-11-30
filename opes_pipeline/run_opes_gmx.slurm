#!/bin/bash -l
#SBATCH --job-name=alox5_h2_opes
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --gres=gpu:1
#SBATCH --time=24:00:00
#SBATCH --signal=B:USR1@900
#SBATCH --output=%x_%j.out
# Submit from the project folder under /home/uabqut17 (it must contain alox5.top/.gro/.ndx, mdp/, *.py, run_opes_gmx.sh):
#     sbatch run_opes_gmx.slurm
# Layout: inputs are copied from the submit folder into $SCRATCH, everything runs in $SCRATCH, and the result files are
# copied to the results folder: by default the SAME relative path under $DATA (/home/uabqut17/X/Y -> /data/uabqut/uabqut17/X/Y);
#     RESULTS_TO=home sbatch run_opes_gmx.slurm     keeps them in the submit folder under /home instead.
# A repeated submission first restores the state from the results folder, so the run continues where it stopped.
set -uo pipefail

# ---- submission record (goes into the job log): the environment this job was submitted with, as a copy-paste command
echo "================ submission record ================"
echo "date       : $(date '+%F %T')   host: $(hostname)   job: ${SLURM_JOB_ID:-none}   submit dir: ${SLURM_SUBMIT_DIR:-$PWD}"
SUBMIT_ENV=""
for _v in MAXH BARRIER FIRST LAST FIRST2 LAST2 MONITOR_RANGES MONITOR_WINDOWS SEED PREPROD START PROD_NS UNB_NS T SAVE_PS HEAT_PS DENS_PS CA_PS EQUIL_NS \
          EM1_STEPS EM2_STEPS MAXWARN ALLOW_NETCHARGE TOP NDX GRO0 PLUMED_NUM_THREADS GMX MPIRUN GPU_FLAGS PLUMED_KERNEL LIBSEARCH \
          MODULES_EXTRA EXTRA_LD_DIRS RESULTS_TO RESULTS_DIR ARCHIVE_TO AUTO_RESUBMIT NEED_MB; do
  if [[ -n "${!_v+x}" ]]; then SUBMIT_ENV+="$_v=$(printf '%q' "${!_v}") "; fi
done
echo "command    : ${SUBMIT_ENV}sbatch run_opes_gmx.slurm     (rebuilt from the job environment; variables not listed use the script defaults)"
if [[ -n "${SLURM_JOB_ID:-}" ]] && command -v scontrol >/dev/null 2>&1; then
  scontrol show job "$SLURM_JOB_ID" 2>/dev/null | tr ' ' '\n' | grep -E '^(Command|WorkDir|NumCPUs|TresPerNode|TimeLimit|JobName|StdOut)=' | sed 's/^/slurm      : /'
fi
echo "===================================================="

# ---- adapt if the cluster needs it (partition/account lines above; extra modules here)
if type module >/dev/null 2>&1; then
  # the gromacs/2026.1 binary was built with gcc 13.3.0 / cuda 12.4.1 / openmpi 5.0.3 (see its path). If it fails with
  # "GLIBCXX_3.4.32 not found", load those first, e.g.:  MODULES_EXTRA="gcc/13.3.0 cuda/12.4.1 openmpi/5.0.3" sbatch run_opes_gmx.slurm
  for m in ${MODULES_EXTRA:-}; do module load "$m"; done
  module load gromacs/2026.1
  module list 2>&1
  # module load plumed          # only if "gmx mdrun -h" shows -plumed but it fails to find the PLUMED library
fi
# Libraries the GPU build needs but the gcc/cuda modules do not export on this cluster (only existing directories are added;
# override the list with EXTRA_LD_DIRS="dir1 dir2"). Without the first, gmx_mpi stops with "libcufft.so.11 not found".
for _d in ${EXTRA_LD_DIRS:-/prod/gcc-13.3.0/gcc/lib64 /prod/cuda-12.4.1/cuda/targets/x86_64-linux/lib}; do
  [[ -d "$_d" ]] && export LD_LIBRARY_PATH="$_d${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
done
_gb=$(command -v gmx_mpi || command -v gmx || true)
if [[ -n "$_gb" ]]; then
  echo "ldd check of $_gb:"; ldd "$_gb" 2>&1 | grep 'not found' || echo "  all shared libraries found"
fi
export GMX_MAXBACKUP=-1
export AUTO_RESUBMIT=${AUTO_RESUBMIT:-0}        # 1 = sbatch this script again when production is not finished

SUBMIT_DIR=${SLURM_SUBMIT_DIR:-$PWD}
HOME_ROOT=${HOME:-/home/uabqut17}
case "$SUBMIT_DIR" in
  "$HOME_ROOT"/*) REL=${SUBMIT_DIR#"$HOME_ROOT"/} ;;
  *)              REL=$(basename "$SUBMIT_DIR") ;;
esac
RUN_DIR="${SCRATCH:-}"
[[ -n "$RUN_DIR" ]] || { echo "ERROR: \$SCRATCH must be set"; exit 1; }

# ---- where the results are kept (choose at submission):
#   RESULTS_TO=data  (default)  ->  $DATA/<same relative path>      e.g. /data/uabqut/uabqut17/md/.../opes_gmx
#   RESULTS_TO=home             ->  the submit folder itself (under /home/uabqut17)
#   RESULTS_DIR=/some/path      ->  any folder (overrides RESULTS_TO)
RESULTS_TO=${RESULTS_TO:-data}
if   [[ -n "${RESULTS_DIR:-}" ]]; then DATA_DIR="$RESULTS_DIR"
elif [[ "$RESULTS_TO" == home ]];  then DATA_DIR="$SUBMIT_DIR"
elif [[ "$RESULTS_TO" == data ]];  then
  [[ -n "${DATA:-}" ]] || { echo "ERROR: \$DATA is not set (use RESULTS_TO=home or RESULTS_DIR=...)"; exit 1; }
  DATA_DIR="$DATA/$REL"
else echo "ERROR: RESULTS_TO must be data or home"; exit 1; fi
mkdir -p "$DATA_DIR" "$RUN_DIR"

# ---- full copy of the job: everything in the run directory goes to a folder named after the job id
#   ARCHIVE_TO=same (default) -> <results folder>/<jobid>      ARCHIVE_TO=home -> <submit folder>/<jobid>
#   ARCHIVE_TO=data           -> $DATA/<same relative path>/<jobid>      ARCHIVE_TO=none -> no full copy
JOBID=${SLURM_JOB_ID:-manual$$}
ARCHIVE_TO=${ARCHIVE_TO:-same}
case "$ARCHIVE_TO" in
  same) ARCH_DIR="$DATA_DIR/$JOBID" ;;
  home) ARCH_DIR="$SUBMIT_DIR/$JOBID" ;;
  data) [[ -n "${DATA:-}" ]] || { echo "ERROR: \$DATA is not set (ARCHIVE_TO=data)"; exit 1; }; ARCH_DIR="$DATA/$REL/$JOBID" ;;
  none) ARCH_DIR="" ;;
  *)    echo "ERROR: ARCHIVE_TO must be same, home, data or none"; exit 1 ;;
esac
START_MARK=".job_start_$JOBID"
echo "submit dir : $SUBMIT_DIR"; echo "run dir    : $RUN_DIR"; echo "results dir: $DATA_DIR  (RESULTS_TO=$RESULTS_TO)"; echo "job copy   : ${ARCH_DIR:-none}"

INPUTS="alox5.top alox5.gro alox5.ndx run_opes_gmx.sh make_plumed.py fe_report.py mdp"
# Only these RESULT files are ever copied between $SCRATCH and $DATA. The input files (alox5.*), the intermediate .tpr
# files and the generated .mdp files are never copied, never with --delete, and $DATA can never overwrite an input.
OUT_PATTERNS=('*.gro' '*.cpt' '*.edr' '*.xtc' '*.log' 'prod.tpr' '*.dat' '*.data' 'COLVAR' 'molinfo_helix.pdb' \
              'plumed_variant.txt' '.prod_done' 'ptest/***')
EXCLUDES=(--exclude='alox5.*' --exclude='alox5_dry.*' --exclude='ptest/*.tpr' --exclude='ptest/*.xtc')
NEED_MB=${NEED_MB:-1000}           # expected size of all result files (200 ns solute-only xtc ~ 0.6 GB)

copy_tree() {   # copy_tree FROM TO : whitelisted results only; returns rsync's exit code
  local from=$1 to=$2 rc=0 inc=() p f
  if command -v rsync >/dev/null; then
    for p in "${OUT_PATTERNS[@]}"; do inc+=(--include="$p"); done
    rsync -a --update "${EXCLUDES[@]}" "${inc[@]}" --exclude='*' "$from/" "$to/" || rc=$?
  else
    for p in "${OUT_PATTERNS[@]}"; do
      for f in "$from"/$p; do [[ -f $f && $(basename "$f") != alox5* ]] && { cp -u "$f" "$to/" || rc=$?; }; done
    done
  fi
  return $rc
}
copy_in() {
  for f in $INPUTS; do
    if command -v rsync >/dev/null; then rsync -a --update "$SUBMIT_DIR/$f" "$RUN_DIR/"; else cp -R "$SUBMIT_DIR/$f" "$RUN_DIR/"; fi
  done
  # restore a previous state from $DATA (newer file wins; inputs are excluded so a half-written copy cannot replace them)
  if [[ -n "$(ls -A "$DATA_DIR" 2>/dev/null)" ]]; then copy_tree "$DATA_DIR" "$RUN_DIR" || echo "WARNING: restoring from $DATA_DIR failed"; fi
}
SYNC_FAILS=0
archive_all() {   # copy everything of this job (all files, nothing deleted anywhere) to $ARCH_DIR
  [[ -n "$ARCH_DIR" ]] || return 0
  mkdir -p "$ARCH_DIR" || { echo "WARNING: cannot create $ARCH_DIR"; return 1; }
  local rc=0
  if [[ "$(basename "$RUN_DIR")" == "$JOBID" ]]; then            # per-job scratch: copy the whole directory
    if command -v rsync >/dev/null; then rsync -a --exclude='.job_start_*' "$RUN_DIR"/ "$ARCH_DIR"/ || rc=$?
    else cp -a "$RUN_DIR"/. "$ARCH_DIR"/ || rc=$?; fi
  else                                                            # shared scratch: only what this job wrote
    ( cd "$RUN_DIR" && find . -type f -newer "$START_MARK" ! -name '.job_start_*' -print0 \
        | { if command -v rsync >/dev/null; then rsync -a --from0 --files-from=- ./ "$ARCH_DIR"/; else xargs -0 -I{} cp --parents {} "$ARCH_DIR"/; fi; } ) || rc=$?
  fi
  if (( rc == 0 )); then echo "$(date +%T) full copy of the job in $ARCH_DIR ($(du -sh "$ARCH_DIR" 2>/dev/null | cut -f1))"
  else echo "$(date +%T) ################ FULL COPY TO $ARCH_DIR FAILED (disk quota?) ################"; fi
}
sync_out() {
  if copy_tree "$RUN_DIR" "$DATA_DIR"; then echo "$(date +%T) results copied to $DATA_DIR"
  else
    SYNC_FAILS=$((SYNC_FAILS + 1))
    echo "$(date +%T) ################ RESULT COPY TO $DATA_DIR FAILED (disk quota?) ################"
    echo "   the files stay in $RUN_DIR only; free space in \$DATA and copy them by hand before this job's scratch is cleaned"
  fi
}
# fail fast if $DATA cannot take the results (a quota error at the end would leave them only in $SCRATCH)
if ! dd if=/dev/zero of="$DATA_DIR/.space_test" bs=1M count="$NEED_MB" 2>/dev/null; then
  rm -f "$DATA_DIR/.space_test"
  echo "ERROR: cannot write $NEED_MB MB to $DATA_DIR (disk quota or permissions). Free space in \$DATA (e.g. 'quota -s', 'du -sh \$DATA/*') and resubmit,"
  echo "       or lower NEED_MB if you are sure less is needed."
  exit 1
fi
rm -f "$DATA_DIR/.space_test"
copy_in
cd "$RUN_DIR"
touch "$START_MARK"

# periodic copy (in case the node dies) and a copy on the USR1 warning signal
( while sleep 1800; do sync_out >/dev/null 2>&1; done ) & SYNCPID=$!
trap 'echo "USR1: copying results"; sync_out; archive_all' USR1

bash run_opes_gmx.sh &
PID=$!
RC=999
while [[ $RC == 999 ]]; do
  wait "$PID"; RC=$?
  kill -0 "$PID" 2>/dev/null && RC=999        # wait was interrupted by the USR1 trap, the driver still runs
done
pkill -P "$SYNCPID" 2>/dev/null; kill "$SYNCPID" 2>/dev/null; wait "$SYNCPID" 2>/dev/null     # stop the periodic copy (and its sleep)
sync_out
archive_all
echo "driver exit code: ${RC:-0}"

# exit code 3 = production stopped at the wall-time limit (not an error)
if [[ "${RC:-0}" == 3 && "$AUTO_RESUBMIT" == 1 ]]; then
  (cd "$SUBMIT_DIR" && sbatch run_opes_gmx.slurm)
fi
[[ "${RC:-0}" == 0 || "${RC:-0}" == 3 ]]
