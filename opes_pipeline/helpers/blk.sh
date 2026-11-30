#!/bin/bash
# Block summary of an OPES COLVAR (read-only, single core): blk.sh COLVAR [block_ns]
# Columns assumed: time(ps) cv ... opes.rct(6) opes.zed(7) opes.neff(8) opes.nker(9)  -> only valid when COLVAR has the 1D layout
# (time, cv, ee, rg, opes.bias, opes.rct, opes.zed, opes.neff, opes.nker). For 2D/monitor layouts use analyse_colvar.py.
f=${1:-COLVAR}; b=${2:-10}
grep -v '^#' "$f" | awk -v b=$b '
{ t=$1/1000; k=int(t/b);
  if (k!=kp && n>0) { out(); }
  kp=k; n++; s+=$2; if($2<8)lo++; if($2>12)hi++; r=$6; z=$7; ne=$8; nk=$9;
  st=($2<7)?-1:(($2>13)?1:st0); if(st!=0 && st0!=0 && st!=st0) cr++; if(st!=0) st0=st
  if(NR==1){st0=0}
  if($2>mx)mx=$2; tl=t }
END{ out() }
function out(){ printf "%6.1f-%6.1f ns  cv=%5.2f  <8:%3.0f%%  >12:%3.0f%%  max=%5.2f  rct=%6.1f  zed=%4.2f  neff=%7.1f  nker=%3d  crossings(<7<->>13)=%d\n", kp*b, tl, s/n, 100*lo/n, 100*hi/n, mx, r, z, ne, nk, cr; n=0;s=0;lo=0;hi=0;mx=0;cr=0 }'
