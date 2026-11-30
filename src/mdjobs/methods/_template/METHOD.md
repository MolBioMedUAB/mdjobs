# _template — a toy method on the mock engine (copy it with `mdjobs dev new-method`)

## Scientific question
None: this method exists to exercise every runnable stage type of the generic runner and to be the starting point of a real method.

## Method and references
Seven toy stages: two engine stages, a Python generate stage, an engine probe with fallback candidates, segmented production,
a gate that may extend production, and one checkpointed run with a wall-time budget. No literature; the mock engine writes
deterministic digests instead of trajectories.

## Engine(s) and capabilities
`mock` (test machines only: `engines.mock.cmd` in machines.yaml). Nothing is unverified because nothing is real.

## Starting point
`prepare.chain: none`; the single input is `system.input`, a text file.

## Stage plan
| # | stage name | stage type | engine call / Python | inputs | outputs | done marker | restart files |
|---|---|---|---|---|---|---|---|
| 1 | min | EngineStage | mock `run` | inputs/min.in | min.out | min.done | min.out |
| 2 | equil | EngineStage | mock `run` | inputs/equil.in, min.out | equil.out | equil.done | equil.out |
| 3 | generate | GenerateStage | Python | equil.out | generated.in | generated.in exists | generated.in | <!-- kind:generate -->
| 4 | probe | ProbeStage | mock `probe` per candidate | | variant.txt | variant.txt non-empty | variant.txt | <!-- kind:probe -->
| 5 | prod | SegmentedStage | mock `run` per segment | inputs/prod.in | prod_NNN.out | prod_NNN.done | prod_NNN.out | <!-- kind:segmented -->
| 6 | gate | CheckStage | Python | prod_NNN.done | verdict in state.json | cached verdict | state.json | <!-- kind:check -->
| 7 | long | CheckpointedStage | mock `ckrun`, `-maxh` budget | inputs/long.in | long.out | long.done | long.ckpt | <!-- kind:checkpointed -->

## YAML block
See `examples/toy.yaml` (every field, with its default).

## Defaults and provenance
| field | default | provenance |
|---|---|---|
| `toy.seed_label` | `toy` | agent proposal — unconfirmed |
| `toy.steps_per_unit` | 100 | agent proposal — unconfirmed |
| `toy.equil_steps` | 200 | agent proposal — unconfirmed |
| `toy.prod_units` | 6 | agent proposal — unconfirmed | <!-- kind:segmented -->
| `toy.seg_units` | 2 | agent proposal — unconfirmed | <!-- kind:segmented -->
| `toy.gate_enabled` | true | agent proposal — unconfirmed | <!-- kind:check -->
| `toy.gate_min_units` | 4 | agent proposal — unconfirmed | <!-- kind:check -->
| `toy.gate_extend_units` | 2 | agent proposal — unconfirmed | <!-- kind:check -->
| `toy.long_units` | 3 | agent proposal — unconfirmed | <!-- kind:checkpointed -->
| `toy.probe_candidates` | `[A, B]` | agent proposal — unconfirmed | <!-- kind:probe -->

## Identity fields
`replica`, the `toy` fields that change what the stages compute (`seed_label`, `steps_per_unit`, `equil_steps` and, when present,
`seg_units`) and the sha256 of `system.input`. Lengths (`prod_units`, `long_units`), the gate settings and SLURM resources are not
identity: a longer value extends the run.

## Outputs and analysis
`*.out`, `variant.txt`, `generated.in`. No analysis subcommands.

## Sanity checks and failure modes
The mock engine can be told to fail (`MOCK_FAIL_LABEL`), to hit the wall-time budget (`MOCK_WALLTIME_UNITS`), to reject a probe
candidate (`MOCK_REJECT_VARIANTS`) and to kill the runner between stages (`MOCK_KILL_PARENT`).

## Validation plan
1. Mock scenarios: tests/methods/_template (gate stop and extension, probe fallback, wall-time stop and resume, failure).
2. Smoke run on a real engine: not applicable.
3. Known-answer test: not applicable.

## Open questions for the user
None.
