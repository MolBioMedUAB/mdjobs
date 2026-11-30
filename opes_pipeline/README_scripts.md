# OPES helix-alpha2 scripts (GROMACS 2026.4 + PLUMED 2.10), latest versions

Not run on the workstation as a whole: every part was tested with a mock `gmx` only, except what was run earlier on mirfakts
(the 172-198 runs with run_opes_gmx.sh, BARRIER 50 and 80).

## Files
- `setup_helix_cv_run.sh` + `setup_helix_cv_run.conf`: make `BASE/rep<N>` from a finished unbiased run (`SRC`); nothing is submitted. Edit the conf paths first.
- `make_plumed.py`: writes `plumed.dat` + `molinfo_helix.pdb` (biased CV `--first/--last`, optional 2nd CV `--first2/--last2`, `--monitor-ranges`, `--monitor-windows`).
- `run_opes_gmx.sh`: driver (stages em1..unbiased, then OPES production; restart from prod.cpt + State.data).
- `run_opes_gmx.slurm`: Slurm wrapper (copies inputs, restores results, writes the submission record into the job log).
- `helpers/`: `extract_cv_frames.sh` (PDB frames at chosen CV values), `blk.sh` (10 ns block summary, 1D COLVAR layout), `analyse_colvar.py` (block means, round trips, Kish ESS, half-vs-half profile, any layout), `fe_report.py` (Fe-site report used by the driver), `amber2gmx.py` + `check_topology.py` (Amber to GROMACS conversion and energy check).
- `mdp/`: stage templates (production uses prod.mdp).

## Variables (env or the printed sbatch line; defaults in brackets)
`BARRIER`[50] `FIRST`[172] `LAST`[198] `FIRST2`[0] `LAST2`[0] (both > 0 = 2D OPES) `MONITOR_RANGES`[] `MONITOR_WINDOWS`[] (e.g. 172-198 -> windows.dat)
`PREPROD`[auto] (0 = skip em..unbiased, start from `START`[unbiased].gro/.cpt) `SEED`[-1 = random] `PROD_NS`[200] `UNB_NS`[50] `MAXH`[23.3; use 8000 here]
`GMX` `PLUMED_KERNEL` `RESULTS_TO`[data; use home here] `ARCHIVE_TO` `AUTO_RESUBMIT`.

## Rules
- A resubmission needs the same BARRIER/FIRST/LAST/FIRST2/LAST2 (plumed.dat is rewritten at each production start). SEED only matters when prod.tpr is first made.
- Never copy new scripts into a folder whose job is running.
- Files each replica folder needs: alox5.top alox5.gro alox5.ndx fe_report.py mdp/ unbiased.gro unbiased.cpt plumed_variant.txt make_plumed.py run_opes_gmx.sh run_opes_gmx.slurm (the setup script copies them).
- `reweight_fes.py` of the OpenMM version is not included: it weights by exp(bias/kT) without opes.rct.
