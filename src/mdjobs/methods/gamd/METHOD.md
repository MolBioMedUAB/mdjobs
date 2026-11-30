# gamd — equilibration, stabilization gate and Gaussian accelerated MD with Amber

## Scientific question
Enhanced sampling of slow conformational changes (ALOX5 in solution and in a membrane) without choosing collective variables,
with a boost potential whose statistics allow cumulant reweighting (`analyse gamd reweight-*`).

## Method and references
The `amber_standard` chain (minimisation, heating, restrained NPT, 07 unrestrained NPT at 2 fs) is checked by a stabilization gate;
then one GaMD equilibration run collects cMD statistics and equilibrates the boost (`irest_gamd=0`), and production runs in
segments with the boost parameters frozen (`irest_gamd=1`). GaMD: Miao, Feher, McCammon, J. Chem. Theory Comput. 2015, 11, 3584,
doi:10.1021/acs.jctc.5b00436. Keywords checked against the legacy pipeline only (Amber 26.3, gamd.log columns confirmed by the
user); nothing has run on a real engine from mdjobs yet.

## Engine(s) and capabilities
`amber` (pmemd for the first stage, pmemd.cuda for the rest; cpptraj optional for coords/*.pdb). PLUMED is not available with pmemd.

## Starting point
`prepare.chain: amber_standard`, from the topology and coordinates in `system`. `gamd.start` may replace the start of the GaMD
equilibration with another restart file.

## Stage plan
| # | stage | type | engine call / Python | inputs | outputs | done marker | restart files |
|---|---|---|---|---|---|---|---|
| 1 | 01_Min … 06_Calpha | EngineStage (Density: SegmentedStage chunks) | pmemd / pmemd.cuda | inputs/NN.in | NAME.mdin/out/rst7 | NAME.done | NAME.rst7 |
| 2 | 07_Prod | SegmentedStage | pmemd.cuda | inputs/07_Prod.in | 07_Prod_NNN.* | NNN.done | rst7, out |
| 3 | 07_gate | CheckStage | Python (check_equil maths) | 07_Prod_NNN.out | 07_Prod.equil_check.txt | verdict | state.json |
| 4 | 09_GaMD_Equil | EngineStage | pmemd.cuda | inputs/09 (written at build) | gamd.log, frozen gamd-restart | .done | rst7, frozen file |
| 5 | 10_GaMD_Prod | SegmentedStage (MD steps) | pmemd.cuda | inputs/10 | 10_GaMD_Prod_NNN.*, gamd.log | NNN.done | rst7 |

## YAML block
See `examples/gamd_solution.yaml` and `examples/gamd_membrane.yaml` (every field with its default).

## Defaults and provenance
| field | default | provenance: literature (DOI) / user decision (date) / legacy script / agent proposal — unconfirmed |
|---|---|---|
| `system.nsolute` | `auto` | legacy script |
| `md.temp_k` | 310.0 | agent proposal — unconfirmed |
| `md.cut_a` | 10.0 | legacy script |
| `md.barostat` | `berendsen` | user decision (2026, CLAUDE.md §12: one barostat everywhere) |
| `md.traj_ps` | 100 | legacy script |
| `md.prod_ns` | 250 | legacy script |
| `md.seg_ns` | 25 | legacy script |
| `md.dens_chunks` | 5 | legacy script |
| `md.chunked_stages` | `[Density]` | legacy script |
| `md.cpu_stages` | `[]` | legacy script |
| `md.max_box_restarts` | 5 | legacy script |
| `md.save_coords` | true | legacy script |
| `md.pdb_mask` | null | legacy script |
| `sanity.enabled` | true | legacy script |
| `sanity.watch_s` | 120 | legacy script |
| `sanity.density_min` | 0.90 | legacy script |
| `sanity.density_max` | 1.20 | legacy script |
| `gate.enabled` | true | legacy script |
| `gate.window_ns` | 75 | agent proposal — unconfirmed (calibrated on one 600 ns membrane run) |
| `gate.blocks` | 6 | agent proposal — unconfirmed |
| `gate.extend_ns` | 0 | legacy script |
| `gamd.mode` | `dual` | agent proposal — unconfirmed |
| `gamd.prod_ns` | 500 | legacy script |
| `gamd.sigma0p` | 6.0 | agent proposal — unconfirmed |
| `gamd.sigma0d` | 6.0 | agent proposal — unconfirmed |
| `gamd.ie` | 1 | agent proposal — unconfirmed |
| `gamd.cmd_aves` | 10 | agent proposal — unconfirmed (ntave = 4 x NATOM rounded up to 10000) |
| `gamd.eb_aves` | 10 | agent proposal — unconfirmed |
| `gamd.prep_aves` | 2 | agent proposal — unconfirmed |
| `gamd.ensemble` | `nvt` | agent proposal — unconfirmed (set after an NPT box blow-up in a first real run) |
| `gamd.start` | null | legacy script |

## Identity fields
system type, topology and coordinates (paths and sha256), protein/het residues, nsolute, temperature, cutoff, barostat,
trajectory interval, seg_ns, 07 prefix (the legacy `run_config.txt`), plus `dens_chunks` and `chunked_stages`.
Not identity: `md.prod_ns`, `gamd.prod_ns` (longer values extend), gate and sanity settings, SLURM resources. After
09_GaMD_Equil is done, changing mode, sigma0, iE, the window multiples or the ensemble is refused (the boost is frozen).

## Outputs and analysis
Legacy file names. `10_GaMD_Prod_*.gamd.log` are the reweighting data (`mdjobs analyse gamd reweight-prep|reweight-pmf`);
`09_GaMD_Equil.gamd.log` must not be reweighted. `07_Prod.equil_check.txt` holds the gate table.

## Sanity checks and failure modes
Overflowed fields (`****`, also watched while running), density window on the 07 and GaMD stages, NaN / vlimit, box-change
restarts of NPT setup stages, leftover restart files of an earlier attempt, missing gamd-restart.dat. Gate failure: exit 3.

## Validation plan
1. Mock scenarios A–L of the legacy run_tests.sh (tests/methods/gamd), driver parity with run_MD.sh, conformance suite.
2. Smoke run on a real engine: `mdjobs run <dir> --smoke` (a few steps of every stage, no gate) on mirfakts, then check
   `dryrun/09_GaMD_Equil.gamd.log` columns and the first lines of the `.out` files. **Not done yet.**
3. Compare one short real run against `run_MD.sh` on the same node (same inputs, same seeds). **Not done yet.**

## Open questions for the user
GaMD with the semi-isotropic coupling of the membrane inputs (CLAUDE.md §12, still open).
