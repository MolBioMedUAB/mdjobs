#!/bin/bash
# One array task = one INDEPENDENT chain (replica): its own directory ${RUN_ROOT}/${RUN_PREFIX}<N>, own random seeds from the heating stage on.
# Everything model-specific is set in the CONFIG block below. Nothing else in the package contains a model file, system name or path.
#   sbatch run_MD.slurm                       # replicas given by --array
#   DRY_RUN=1 sbatch --array=1 --time=00:30:00 run_MD.slurm      # tiny test of every stage with the real engines first
#   bash submit_chain.sh 12                   # chain 12 submissions (afterany); the driver resumes at the first unfinished stage
#SBATCH --job-name=md_pipeline
#SBATCH --partition=<GPU_PARTITION>
#SBATCH --gres=gpu:1
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --time=<WALLTIME>
#SBATCH --array=1-1
#SBATCH --output=logs/%x_%A_%a.log
set -euo pipefail
HERE=${SLURM_SUBMIT_DIR:-$PWD}
##################################### CONFIG #####################################
# --- model (REQUIRED; relative paths are relative to the directory you submit from)
SYSTEM=""                      # membrane | solution
MODEL_PRMTOP=""                # topology (parm7)
MODEL_INPCRD=""                # starting coordinates (rst7)
PROT_RES=""                    # protein residues for the backbone / CA restraints, e.g. 1-672        (python3 scripts/topo_info.py <parm7> shows the layout)
HET_RES=""                     # residues restrained with the protein (metal site, bound ions), e.g. 673-677, or none
# --- where things are
SCRIPTS_DIR=""                 # folder holding run_MD.sh, scripts/ and templates/ (empty = the submit directory)
RUN_ROOT=""                    # parent of the replica directories (empty = the submit directory)
RUN_PREFIX="rep"               # replica directory = ${RUN_ROOT}/${RUN_PREFIX}<array index>
AMBER_MODULE=""                # `module load` name; leave empty if AMBERHOME and PATH are already set
# --- options (the values shown are the driver defaults; see the header of run_MD.sh)
NSOLUTE=""                     # empty = detected from the topology
TEMP=310.0; CUT=10.0; BAROSTAT=berendsen; TRAJ_PS=100
PROD_NS=250; SEG_NS=25         # unrestrained 2 fs equilibration stage and segment length
GATE=on; GATE_WINDOW_NS=75; GATE_EXTEND_NS=0
GAMD=1; GAMD_MODE=dual; GAMD_PROD_NS=500
##################################################################################
for v in SYSTEM MODEL_PRMTOP MODEL_INPCRD PROT_RES HET_RES; do [ -n "${!v}" ] || { echo "CONFIG: $v is empty" >&2; exit 1; }; done
rel() { case "$1" in /*) echo "$1";; *) echo "$HERE/$1";; esac; }
[ -z "$AMBER_MODULE" ] || module load "$AMBER_MODULE"
SCRIPTS_DIR=$(rel "${SCRIPTS_DIR:-.}"); RUN_ROOT=$(rel "${RUN_ROOT:-.}")
export SYSTEM PROT_RES HET_RES NSOLUTE TEMP CUT BAROSTAT TRAJ_PS PROD_NS SEG_NS GATE GATE_WINDOW_NS GATE_EXTEND_NS GAMD GAMD_MODE GAMD_PROD_NS SCRIPTS_DIR
export MODEL_PRMTOP=$(rel "$MODEL_PRMTOP") MODEL_INPCRD=$(rel "$MODEL_INPCRD")
export REP=${SLURM_ARRAY_TASK_ID:-1}
mkdir -p "$HERE/logs" "$RUN_ROOT/$RUN_PREFIX$REP"; cd "$RUN_ROOT/$RUN_PREFIX$REP"
if [ -x "${AMBERHOME:-/nonexistent}/bin/pmemd.MPI" ]; then export PMEMD_CPU="mpirun -np ${SLURM_CPUS_PER_TASK:-8} $AMBERHOME/bin/pmemd.MPI"; fi
bash "$SCRIPTS_DIR/run_MD.sh"
