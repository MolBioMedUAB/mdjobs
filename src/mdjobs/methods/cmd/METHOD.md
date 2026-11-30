# cmd — conventional MD with Amber (equilibration, unrestrained stage, stabilization gate)

## Scientific question
Equilibrated and unrestrained trajectories of a system (solution or membrane) for conventional analysis, and the starting
point of enhanced-sampling runs. The 4 fs / HMR long stage (08_Long) is added in M7.

## Method and references
Minimisation, heating, restrained NPT equilibration and an unrestrained 07 NPT stage at 2 fs in segments (LEGACY_SPEC A),
followed by the stabilization gate (system-level drift of energy, volume, density and temperature). Same as the `gamd` method with
`GAMD=0` in the legacy driver. Engine: Amber pmemd / pmemd.cuda; nothing has run on a real engine from mdjobs yet.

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

## Identity fields
As `gamd` (without the GaMD settings): the legacy `run_config.txt` set plus `dens_chunks` and `chunked_stages`.

## Outputs and analysis
Legacy file names; `coords/*.rst7|pdb`; `07_Prod.equil_check.txt`.

## Sanity checks and failure modes
As `gamd` without the GaMD stages. Gate failure: exit 3 (08_Long is not started once it exists).

## Validation plan
1. Mock scenarios (tests/methods/cmd), driver parity with `run_MD.sh` (GAMD=0), conformance suite.
2. Smoke run on a real engine. **Not done yet.**

## Open questions for the user
Membrane 08_Long smoke run (CLAUDE.md §12), with M7.
