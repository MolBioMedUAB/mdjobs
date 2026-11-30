#!/bin/bash
# Extract PDB frames of the solute at chosen helix-CV values from an OPES run.
# usage (in the run folder, needs COLVAR, prod.xtc, prod.tpr, alox5.ndx):
#   nice -n 19 ./extract_cv_frames.sh [targets] [nper] [tol]
#   e.g. ./extract_cv_frames.sh "3 7 10 13 15" 2 0.3
# Read-only on the run files; single core; writes frames_cv/*.pdb
set -u
TARGETS=${1:-"3 7 10 13 15"}; NPER=${2:-2}; TOL=${3:-0.3}
GMX=${GMX:-/Soft/GROMACS/gromacs-2026.4-plumed/bin/gmx_mpi}
STRIDE_PS=${STRIDE_PS:-20}       # prod.xtc interval (SAVE_PS)
MINSEP_PS=${MINSEP_PS:-3000}     # frames of one target at least 3 ns apart
export OMP_NUM_THREADS=1
source "$(dirname "$GMX")/GMXRC" 2>/dev/null
mkdir -p frames_cv
# 1) choose frames: last 20 ps of COLVAR excluded (file may still be written)
grep -v '^#' COLVAR | awk -v T="$TARGETS" -v n=$NPER -v tol=$TOL -v st=$STRIDE_PS -v sep=$MINSEP_PS '
BEGIN{nt=split(T,tg," ")}
{ t=$1; if (NR>1 && t<=tl) next; tl=t; last=t; tt[NR]=t; cc[NR]=$2; N=NR; if(t%st==0 && $2>mx){mx=$2;tmx=t} }
END{
  for(k=1;k<=nt;k++){ cnt=0; lastsel=-1e9
    for(i=1;i<=N;i++){ if(tt[i]%st!=0 || tt[i]>last-st*2) continue
      if(cc[i]>=tg[k]-tol && cc[i]<=tg[k]+tol && tt[i]-lastsel>=sep && cnt<n){ printf "%s %d %.3f\n", tg[k], tt[i], cc[i]; cnt++; lastsel=tt[i] } }
  }
  # frame with the maximum CV (rounded to the xtc stride)
  printf "max %d %.3f\n", tmx, mx
}' > frames_cv/frames_list.txt
cat frames_cv/frames_list.txt
# 2) solute-only tpr matching prod.xtc
[ -f frames_cv/solute.tpr ] || printf "Solute\n" | "$GMX" convert-tpr -s prod.tpr -n alox5.ndx -o frames_cv/solute.tpr >frames_cv/convert.log 2>&1 || { echo "convert-tpr failed, see frames_cv/convert.log"; exit 1; }
# 3) dump frames: centre on Protein, whole molecules, output the full solute (protein + Fe + Ca)
while read tag t cv; do
  out=frames_cv/cv${tag}_t${t}ps_cv${cv}.pdb
  printf "Protein\nSystem\n" | "$GMX" trjconv -s frames_cv/solute.tpr -f prod.xtc -dump $t -pbc mol -center -ur compact -o "$out" >frames_cv/trjconv_${tag}_${t}.log 2>&1 \
    && echo "wrote $out" || echo "FAILED $out (see frames_cv/trjconv_${tag}_${t}.log)"
done < frames_cv/frames_list.txt
