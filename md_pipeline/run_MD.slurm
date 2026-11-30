#!/bin/bash
# TEMPLATE, UNTESTED on a cluster: fill in the <...> placeholders. One array task = one replica (own directory rep<N>, own random seeds).
#   sbatch run_MD.slurm                 # replicas 1-3
#   bash submit_chain.sh 6              # chain 6 submissions (afterany) so the full protocol survives the wall-time limit
# Needs in this folder: 01_Min.in ... 08_Long.in, run_MD.sh, alox5_sol.parm7, alox5_sol_hmr.parm7, alox5_sol.rst7
#SBATCH --job-name=alox5_sol_md
#SBATCH --partition=<GPU_PARTITION>
#SBATCH --gres=gpu:1
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --time=<WALLTIME>
#SBATCH --array=1-3
#SBATCH --output=logs/%x_%A_%a.log
set -euo pipefail
module load "${AMBER_MODULE:-CHANGE_ME_amber}"        # must provide pmemd, pmemd.cuda (and pmemd.MPI for a faster 01_Min)
HERE=${SLURM_SUBMIT_DIR:-$PWD}; export REP=${SLURM_ARRAY_TASK_ID:-1}; export PFX=${PFX:-alox5_sol}
mkdir -p "$HERE/logs" "$HERE/rep$REP"; cd "$HERE/rep$REP"
for f in "$HERE"/0?_*.in "$HERE"/$PFX.parm7 "$HERE"/${PFX}_hmr.parm7 "$HERE"/$PFX.rst7; do ln -sf "$f" .; done
if [ -x "$AMBERHOME/bin/pmemd.MPI" ]; then export PMEMD_CPU="mpirun -np ${SLURM_CPUS_PER_TASK:-8} $AMBERHOME/bin/pmemd.MPI"; fi
bash "$HERE/run_MD.sh"
