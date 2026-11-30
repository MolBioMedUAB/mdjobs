#!/bin/bash
# usage: bash submit_chain.sh N [slurm file]   -> submit the slurm file N times, each starting after the previous one ended (afterany).
# The driver resumes at the first unfinished stage. If the stabilization check fails it exits with code 3; the remaining chained jobs then stop at once.
N=${1:-5}; JOB=${2:-run_MD.slurm}; mkdir -p logs
jid=$(sbatch --parsable "$JOB"); echo "submitted $jid"
for i in $(seq 2 "$N"); do jid=$(sbatch --parsable --dependency=afterany:$jid "$JOB"); echo "submitted $jid"; done
