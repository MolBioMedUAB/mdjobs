# cmd — conventional MD with Amber (equilibration, unrestrained stage, stabilization gate, 4 fs HMR production)

## Scientific question
Equilibrated and unrestrained trajectories of a system (solution or membrane) for conventional analysis, and the starting
point of enhanced-sampling runs; then long conventional production at 4 fs with hydrogen-mass repartitioning (08_Long).

## Method and references
Minimisation, heating, restrained NPT equilibration and an unrestrained 07 NPT stage at 2 fs in segments (LEGACY_SPEC A),
followed by the stabilization gate (system-level drift of energy, volume, density and temperature) and, with `long.enabled`,
08_Long: NPT at 4 fs (dt 0.004, gamma_ln 2.0) with the HMR topology, without restraints (md_pipeline, LEGACY_SPEC C). Up to the
gate it is the `gamd` method with `GAMD=0` in the legacy driver. EPtot jumps by about 1.5 % at the 2 fs -> 4 fs switch. Engine: Amber pmemd / pmemd.cuda; nothing has run on a real engine from mdjobs yet.

## Engine(s) and capabilities
`amber` (pmemd for the first stage, pmemd.cuda for the rest; cpptraj optional).

## Starting point
`prepare.chain: amber_standard`, from the topology and coordinates in `system`.

## Stage plan
| # | stage | type | engine call / Python | inputs | outputs | done marker | restart files |
|---|---|---|---|---|---|---|---|
| 1 | 01_Min … 06_Calpha | EngineStage (Density: SegmentedStage chunks) | pmemd / pmemd.cuda | inputs/NN.in | NAME.mdin/out/rst7 | NAME.done | NAME.rst7 |
| 2 | 07_Prod | SegmentedStage | pmemd.cuda | inputs/07_Prod.in | 07_Prod_NNN.* | NNN.done | rst7, out |
| 3 | 07_gate | CheckStage | Python (check_equil maths) | 07_Prod_NNN.out | 07_Prod.equil_check.txt | verdict | state.json |
| 4 | 08_Long (`long.enabled`) | SegmentedStage | pmemd.cuda, HMR topology | inputs/08_Long.in, last 07 restart | 08_Long_NNN.*, 08_Long.hmr.sha256 | NNN.done | rst7 |

## YAML block
See `examples/cmd_solution.yaml` and `examples/cmd_membrane.yaml`.

## Defaults and provenance
| field | default | provenance: literature (DOI) / user decision (date) / legacy script / agent proposal — unconfirmed |
|---|---|---|
| `system.nsolute` | `auto` | legacy script |
| `md.temp_k` | 310.0 | agent proposal — unconfirmed |
| `md.cut_a` | 10.0 | legacy script |
| `md.barostat` | `berendsen` | user decision (2026, CLAUDE.md §12) |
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
| `gate.enabled` | true | user decision (2026, CLAUDE.md §12: gate on by default for cmd) |
| `gate.window_ns` | 75 | agent proposal — unconfirmed |
| `gate.blocks` | 6 | agent proposal — unconfirmed |
| `gate.extend_ns` | 0 | legacy script |
| `long.enabled` | true | user decision (2026, CLAUDE.md §5: cmd adds `long:` enabled) |
| `long.prmtop_hmr` | null | legacy script (`PFX_hmr.parm7`; required when enabled) |
| `long.ns` | 500 | legacy script (LONG_NS) |

## Identity fields
As `gamd` (without the GaMD settings): the legacy `run_config.txt` set plus `dens_chunks` and `chunked_stages`. The HMR
topology is not identity (so 08 can be added later); the first 08 segment records its sha256 in `08_Long.hmr.sha256` and a
change afterwards is refused. Not identity: `long.ns` (longer values add segments).

## Outputs and analysis
Legacy file names; `coords/*.rst7|pdb`; `07_Prod.equil_check.txt`; `08_Long_NNN.nc`.

## Sanity checks and failure modes
As `gamd` without the GaMD stages. Gate failure: exit 3 (08_Long is not started). The 08 segments have the density window.

## Validation plan
1. Mock scenarios (tests/methods/cmd), driver parity with `run_MD.sh` (GAMD=0) and with `md_pipeline/run_MD.sh` for 08_Long,
   the solution 08 template byte-identical to `md_pipeline/08_Long.in` (with mc), conformance suite.
2. Smoke run on a real engine. **Not done yet.**

## Open questions for the user
The membrane 08_Long.in is new (CLAUDE.md §12) and needs a smoke run on a real engine; solution too.
