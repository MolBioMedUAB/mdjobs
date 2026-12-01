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
See `examples/opes_full_2d.yaml` (every field with its default), `examples/opes_from_state_1d.yaml` and
`examples/opes_plumed_cvs.yaml`.

### General `plumed:` block
Given instead of `opes:`. It replaces only the PLUMED input; stages, files and resume are the same.
- `cvs`: `distance` (atoms or centres of mass), `coordination`, `torsion`, `rmsd` (a reference PDB, copied into
  `inputs/`), `gyration`, `alpharmsd`.
- Atoms: `{group: NDX_NAME}`, or one of `residue`, `residues`, `resname` with `atoms: [names]`. `validate` prints them.
- `bias`: at most one of `opes` (`opes_explore` or `opes_metad`; `barrier_kj`, `pace`, `args`) or `metad` (well-tempered:
  `args`, `sigma`, `height_kj`, `pace`, `biasfactor`; hills in HILLS), none of these values with a default; any number of
  `walls`, `restraints` and `moving` restraints (`arg`, `schedule: [{step, at, kappa}, ...]`). PLUMED units: nm, rad,
  kJ/mol. A bias of only moving restraints is steered MD. `mdjobs analyse opes colvar` is for OPES runs; it adds the
  wall and restraint biases to the weights and refuses moving restraints.
- COLVAR columns: every CV, `opes.bias rct zed neff nker` or `metad.bias`, then `wallN.bias`, `restraintN.bias`,
  `movingN.bias` and `movingN.<cv>_work`.
- Without an `alpharmsd` CV the variant probe only checks that PLUMED accepts the input.
- Not yet: path CVs, funnel. After a killed (not stopped) job, HILLS may not match the checkpoint: hills
  are counted twice, or (after a periodic staging copy) missing. The job warns and prints the last HILLS time; trimming is
  by hand.
- Check on real PLUMED before using `movingN.<cv>_work`: it may restart from zero at each resume.

## Defaults and provenance
| field | default | provenance: literature (DOI) / user decision (date) / legacy script / agent proposal — unconfirmed |
|---|---|---|
| `system.type` | `solution` | legacy script; `membrane` = semi-isotropic NPT stages (DEVIATIONS 68, user decision 2026-12-01) |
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
| `opes` | null | agent proposal — unconfirmed (null with a `plumed:` block; otherwise the helix preset with the defaults below) |
| `plumed` | null | user decision 2026-12-01 (general block, CLAUDE.md §5) |
| `plumed.cvs.a.group` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.a.residue` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.a.residues` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.a.resname` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.a.atoms` | `[]` | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.b.group` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.b.residue` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.b.residues` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.b.resname` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.b.atoms` | `[]` | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.atoms.group` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.atoms.residue` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.atoms.residues` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.atoms.resname` | null | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.atoms.atoms` | `[]` | user decision 2026-12-01 (atoms by names or ndx groups) |
| `plumed.cvs.nn` | null | agent proposal — unconfirmed (PLUMED's own default is used) |
| `plumed.cvs.mm` | null | agent proposal — unconfirmed (PLUMED's own default is used) |
| `plumed.cvs.rmsd_type` | `OPTIMAL` | agent proposal — unconfirmed |
| `plumed.cvs.r0_nm` | 0.08 | legacy script (alpharmsd) |
| `plumed.bias.opes` | null | user decision 2026-12-01 (one of opes, metad, or only moving restraints) |
| `plumed.bias.metad` | null | user decision 2026-12-01 (well-tempered metadynamics) |
| `plumed.bias.moving` | `[]` | user decision 2026-12-01 (moving restraints) |
| `plumed.bias.opes.sigma` | null | legacy script (null = SIGMA=ADAPTIVE) |
| `plumed.bias.opes.sigma_min` | null | agent proposal — unconfirmed (no minimum: the legacy 0.1 suits only helicity) |
| `plumed.bias.opes.state_stride` | 5000 | legacy script |
| `plumed.bias.walls` | `[]` | user decision 2026-12-01 (walls and restraints) |
| `plumed.bias.walls.exp` | null | agent proposal — unconfirmed (PLUMED's own default is used) |
| `plumed.bias.restraints` | `[]` | user decision 2026-12-01 (walls and restraints) |
| `plumed.print.stride` | 500 | legacy script |

`opes.cv1` defaults to `{residues: 172-198}` (legacy FIRST/LAST: ALOX5 helix alpha2).

## Identity fields
The sha256 of `system.top/gro/ndx` (from_state also of `<prefix>.gro` and `.cpt`), the protein atom count, cv1, cv2, r0,
barrier, temperature, ee range, monitor ranges and windows (with `plumed:`, the CVs, the bias and the reference files
instead), start mode and prefix. `build` reads the files the job YAML names;
`run` reads the job's own copies in `inputs/`, so a built job does not depend on other folders (and an edited copy refuses
the run). Inputs must lie outside the job directory. Not identity:
lengths (a longer `prod.ns` extends the run), `plumed.print`, `state_stride`, seed (only used before `prod.tpr` exists), pace, sigma_min, strides, engine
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
- The general `plumed:` block has only been run on the mock engine: PLUMED must confirm its syntax in a `--smoke` run.
