#!/bin/bash
# usage: bash submit_chain.sh N   -> submit run_MD.slurm N times, each starting after the previous one ended (run_MD.sh resumes at the first unfinished stage/segment)
N=${1:-5}; mkdir -p logs
jid=$(sbatch --parsable run_MD.slurm); echo "submitted $jid"
for i in $(seq 2 "$N"); do jid=$(sbatch --parsable --dependency=afterany:$jid run_MD.slurm); echo "submitted $jid"; done
