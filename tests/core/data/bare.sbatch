#!/bin/bash -l
#SBATCH --job-name=alox5_rep1
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --chdir=/h/md/alox5/rep1
#SBATCH --output=/h/md/alox5/rep1/logs/%x_%j.log

# Job alox5_rep1 (method some_method, machine box). Written by `mdjobs build`; a hand edit is kept.
# Submit with `mdjobs submit /h/md/alox5/rep1` (or `sbatch submit.sbatch` from the job directory).
#
# No staging: this machine has no paths.scratch in machines.yaml, so the job runs in the job directory.
# To run in $SCRATCH, set paths.scratch for the machine and build again.
set -o pipefail

echo "================ submission record ================"
echo "date: $(date '+%F %T')   host: $(hostname)   job: ${SLURM_JOB_ID:-none}"
echo "command: mdjobs run "/h/md/alox5/rep1 "$*"
echo "===================================================="

# exit code 4 (wall-time budget reached, resubmit to continue) is reported to SLURM as success
export MDJOBS_WRAPPER=1
exec mdjobs run /h/md/alox5/rep1 "$@"
