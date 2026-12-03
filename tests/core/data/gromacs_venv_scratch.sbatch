#!/bin/bash -l
#SBATCH --job-name=alox5_rep1
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --gres=gpu:a100:1
#SBATCH --partition=gpu
#SBATCH --time=24:00:00
#SBATCH --chdir=/h/md/alox5/rep1
#SBATCH --output=/h/md/alox5/rep1/logs/%x_%j.log
#SBATCH --signal=B:USR1@900

# Job alox5_rep1 (method some_method, machine box). Written by `mdjobs build`; a hand edit is kept.
# Submit with `mdjobs submit /h/md/alox5/rep1` (or `sbatch submit.sbatch` from the job directory).
#
# Staging: `mdjobs run` (last line) makes these copies inside the job.
#   1. copy the input files and earlier results to $SCRATCH (or a mdjobs-* folder in it)
#   2. run the simulation there
#   3. copy the results back to /h/md/alox5/rep1
#      every 1800 s, before the time limit and at the end
#   full copy of the job: /h/md/alox5/rep1/<job id>/
# To change the destination, set staging.results_to (home | data | a path) in job.yaml and build again.
set -o pipefail

echo "================ submission record ================"
echo "date: $(date '+%F %T')   host: $(hostname)   job: ${SLURM_JOB_ID:-none}"
echo "command: mdjobs run "/h/md/alox5/rep1 "$*"
echo "===================================================="

# modules: python first, then the engine
if type module >/dev/null 2>&1; then
  module load python/3.11
  module load gcc/13
  module load gromacs/2026
fi

# libraries the engine build needs (only folders that exist)
for d in "/prod/gcc/lib64" "/prod/cuda lib"; do
  if [ -d "$d" ]; then export LD_LIBRARY_PATH="$d${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"; fi
done

export PLUMED_KERNEL="/p/libplumedKernel.so"
export ODD="a \"b\" \$(c) \`d\` $HOME"
export GMX_MAXBACKUP=-1

# the Python environment that holds mdjobs
source "/envs/mdjobs/bin/activate"

# exit code 4 (wall-time budget reached, resubmit to continue) is reported to SLURM as success
export MDJOBS_WRAPPER=1
exec mdjobs run /h/md/alox5/rep1 "$@"
