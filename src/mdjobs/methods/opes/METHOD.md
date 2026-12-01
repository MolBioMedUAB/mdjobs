# opes — OPES-explore on helicity (ALPHARMSD) with GROMACS and PLUMED

## Scientific question
How the helicity of chosen stretches (legacy: ALOX5 helix alpha2, residues 172-198) changes between its folded, partly
unfolded and unfolded states, and what free-energy differences separate them (reweighting of the OPES run).

## Method and references
Preparation in GROMACS (two minimisations, restrained NVT heating, restrained NPT, unrestrained NPT at 4 fs with a
hydrogen-mass-repartitioned topology), an unbiased NVT run in which PLUMED only prints the CVs, then NVT production with
OPES_METAD_EXPLORE on one or two ALPHARMSD CVs. OPES explore: Invernizzi and Parrinello, J. Chem. Theory Comput. 2022, 18,
3988, doi:10.1021/acs.jctc.2c00152. ALPHARMSD: Pietrucci and Laio, J. Chem. Theory Comput. 2009, 5, 2197,
doi:10.1021/ct900202f. Checked against the legacy scripts only (GROMACS 2026, PLUMED 2.10); nothing has run on a real engine
from mdjobs yet.

## Engine(s) and capabilities
`gromacs_plumed` (`engines.gromacs.plumed: true` in machines.yaml). `gmx --version` must report PLUMED support.

## Starting point
`start.mode: full`: the self-contained `.top`, `.gro` and `.ndx` of `system` (from the legacy `amber2gmx.py`, which also writes
the position restraints and the ndx groups System and Solute). `start.mode: from_state`: `<prefix>.gro`, `<prefix>.cpt` and
`plumed_variant.txt` of a finished run, copied into the job at build; no preparation, production only.

## Stage plan
| # | stage | type | engine call / Python | inputs | outputs | done marker | restart files |
|---|---|---|---|---|---|---|---|
| 1 | em1, em2 | EngineStage (grompp + mdrun) | mdrun (CPU defaults) | inputs/NAME.mdp | NAME.gro | complete NAME.gro | NAME.cpt |
| 2 | heat, density, calpha, equil | EngineStage (grompp + mdrun) | mdrun -cpt 15 with GPU flags | inputs/NAME.mdp, previous .gro/.cpt | NAME.gro/.cpt | complete NAME.gro | NAME.cpt |
| – | from_state | GenerateStage | copies inputs/start/ | start files | `<prefix>`.gro/.cpt, plumed_variant.txt | files exist | same |
| 3 | grompp_unbiased | EngineStage | grompp | equil.gro/.cpt | unbiased.tpr | checked .tpr (no grompp_check log left), or unbiased done | – |
| 4 | plumed_variant | ProbeStage | mdrun -nsteps 2 on CPU in ptest/ | a .tpr | plumed_variant.txt | file | same |
| 5 | plumed_unbiased | GenerateStage | helix preset, no bias | .gro | plumed.dat, molinfo_helix.pdb | unbiased done | – |
| 6 | unbiased (0 ns = skipped) | CheckpointedStage | mdrun -plumed -cpt 15 -maxh | unbiased.tpr | unbiased.gro, unbiased_colvar.dat | complete unbiased.gro | unbiased.cpt |
| 7 | grompp_prod | EngineStage | grompp (ld-seed) | unbiased or equil (or `<prefix>`) | prod.tpr, .prod_target_ps | checked .tpr, or prod done | prod.tpr |
| 8 | plumed_prod | GenerateStage | helix preset, OPES explore | .gro | plumed.dat | prod finished | – |
| 9 | prod | CheckpointedStage | mdrun -plumed -cpt 15 -maxh | prod.tpr | prod.gro, COLVAR, Kernels.data, State.data | .prod_done | prod.cpt, State.data |

A wall-time stop of `unbiased` or `prod` exits 4; the next job continues from the checkpoint with `RESTART` and
`STATE_RFILE`. Raising `prod.ns` extends `prod.tpr` (`gmx convert-tpr -extend`) and continues. A hand edit of
`inputs/prod.mdp` made before `prod.tpr` exists is used as it is.

## YAML block
See `examples/opes_full_2d.yaml` (every field with its default) and `examples/opes_from_state_1d.yaml`.

## Defaults and provenance
| field | default | provenance: literature (DOI) / user decision (date) / legacy script / agent proposal — unconfirmed |
|---|---|---|
| `system.protein_atoms` | `auto` | legacy script (atoms before FE1) |
| `system.protein_end_resname` | `FE1` | user decision (2026, DEVIATIONS 7: configurable, legacy value as default) |
| `system.allowed_grompp_warnings` | `[net_charge]` | legacy script (ALLOW_NETCHARGE=1, the MCPB net charge) |
| `md.temp_k` | 310.0 | agent proposal — unconfirmed |
| `start.mode` | `full` | legacy script |
| `start.from_dir` | null | legacy script |
| `start.prefix` | `unbiased` | legacy script (START) |
| `start.mdp_from` | `source` | legacy script (setup_helix_cv_run.sh copies mdp/) |
| `stages.em1_steps` | 3000 | legacy script |
| `stages.em2_steps` | 10000 | legacy script |
| `stages.heat_ps` | 100 | legacy script |
| `stages.dens_ps` | 500 | legacy script |
| `stages.ca_ps` | 1000 | legacy script |
| `stages.equil_ns` | 5 | legacy script |
| `stages.unbiased_ns` | 50 | legacy script |
| `prod.ns` | 200 | legacy script |
| `prod.save_ps` | 20 | legacy script |
| `prod.seed` | `auto` | user decision (2026, CLAUDE.md §12: replica*100000+1) |
| `prod.maxh` | `machine` | legacy script (MAXH; 23.3 h when the machine gives none) |
| `opes.cv2` | null | legacy script |
| `opes.barrier_kj` | 100 | user decision 2026-12-01 (legacy setup script; the legacy driver defaulted to 50, DEVIATIONS 63) |
| `opes.pace` | 500 | legacy script |
| `opes.sigma_min` | 0.1 | legacy script |
| `opes.r0_nm` | 0.08 | legacy script |
| `opes.colvar_stride` | 500 | legacy script |
| `opes.state_stride` | 5000 | legacy script |
| `opes.ee_residues` | `172-198` | legacy script |
| `opes.monitor_ranges` | `[]` | legacy script |
| `opes.monitor_windows` | null | legacy script |
| `engine.plumed_num_threads` | 1 | legacy script (measured: ALPHARMSD 160x slower with the GROMACS thread count) |
| `engine.gpu_flags` | `-nb gpu -pme gpu` | legacy script |
| `engine.maxwarn` | 0 | legacy script |
| `site_report` | null | legacy script (fe_report.py was always on; now a YAML hook, DEVIATIONS 7) |

`opes.cv1` defaults to `{residues: 172-198}` (legacy FIRST/LAST: ALOX5 helix alpha2).

## Identity fields
The sha256 of `system.top/gro/ndx` (from_state also of `<prefix>.gro` and `.cpt`), the protein atom count, cv1, cv2, r0,
barrier, temperature, ee range, monitor ranges and windows, start mode and prefix. `build` reads the files the job YAML names;
`run` reads the job's own copies in `inputs/`, so a built job does not depend on other folders (and an edited copy refuses
the run). Inputs must lie outside the job directory. Not identity:
lengths (a longer `prod.ns` extends the run), seed (only used before `prod.tpr` exists), pace, sigma_min, strides, engine
settings, SLURM resources.

## Outputs and analysis
Legacy file names: COLVAR, Kernels.data, State.data, plumed.dat, molinfo_helix.pdb, prod.*, unbiased.*, unbiased_colvar.dat,
windows.dat. Analysis (M5): `mdjobs analyse opes colvar|blocks|frames`.

## Sanity checks and failure modes
GROMACS start-up (with the old libstdc++ retry), grompp warnings beyond the allowed ones, PLUMED support, every PLUMED
variant rejected, a missing `.gro` after mdrun, `-maxh` stop (exit 4). The site report prints the metal-ligand distances.

## Validation plan
Mock: conformance suite, scenarios (full, from_state, variant fallback, wall-time and resume, grompp warnings, staging
whitelist), parity of the engine calls, mdp files and plumed.dat with `run_opes_gmx.sh`. Real engine: a `--smoke` run on
mirfakts, then check that a cancelled heat stage leaves no `heat.gro`, and that extending a finished production works.

## Open questions for the user
- Is `gmx convert-tpr -extend` acceptable to extend a finished production (the legacy driver could not)?
- The general `plumed: {cvs, bias, print}` block (CLAUDE.md §5) is not implemented; which CVs/biases are needed first?
