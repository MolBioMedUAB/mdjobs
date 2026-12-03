#!/bin/bash -l
#SBATCH --job-name=alox5_rep1
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --chdir=/h/md/alox5/rep1
#SBATCH --output=/h/md/alox5/rep1/logs/%x_%j.log
#SBATCH --signal=B:USR1@60
#SBATCH --mem=4G

# Job alox5_rep1 (method some_method, machine box). Written by `mdjobs build`; a hand edit is kept.
# Submit with `mdjobs submit /h/md/alox5/rep1` (or `sbatch submit.sbatch` from the job directory).
#
# Staging: `mdjobs run` (last line) makes these copies inside the job.
#   1. copy the input files and earlier results to /scratch (or a mdjobs-* folder in it)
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

export AMBERHOME="/soft/amber"

# the conda environment that holds mdjobs
source "/opt/conda/etc/profile.d/conda.sh"
conda activate mdjobs

# exit code 4 (wall-time budget reached, resubmit to continue) is reported to SLURM as success
export MDJOBS_WRAPPER=1
exec mdjobs run /h/md/alox5/rep1 "$@"
