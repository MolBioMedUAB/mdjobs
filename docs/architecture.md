# Architecture

For people changing the code. Adding a method step by step: [ADDING_A_METHOD](ADDING_A_METHOD.md).

## Layout

```
src/mdjobs/
  cli.py              typer application
  core/               method-independent: configuration, machines, registry, job directory, identity,
                      stage types, runner, state, processes, status, clone
  core/slurm/         batch script template, sbatch/squeue/sacct, staging
  engines/            adapters: amber, gromacs, mock
  blocks/             amber/, gromacs/, plumed/, analysis/ and tokens.py (@TOKEN@ templates)
  methods/<name>/     one plugin per method; _template is the model
  convert/            Amber to GROMACS
  scaffold.py         `mdjobs dev new-method`
  yaml_reference.py   `mdjobs dev yaml-reference`
```

The code a job runs needs only the standard library, pydantic and PyYAML (plus typer for the command line and Jinja2 at build
time). numpy, matplotlib, scipy and ParmEd are imported by analysis and conversion only.

## From YAML to engine

1. `core.config.load_job` reads the YAML, picks the method, detects the machine, fills placeholders and validates against a
   model made of `JobBase` plus the method's `config_model`.
2. `core.jobdir.core_issues` adds machine, engine and stage checks to the plugin's `validate`.
3. `core.jobdir.build_job` checks the directory may be touched, calls `plugin.build` into a temporary folder, installs the files
   (keeping hand edits) and writes the batch script, resolved job and identity.
4. `core.slurm.staging.execute` (behind `mdjobs run`) stages through scratch or runs in place.
5. `core.runner.Runner` compares the identity, takes a lock, runs the adapters' preflight and walks the stage list.

`core.proc.run_command` refuses to start any program unless `MDJOBS_PHASE` is `run` or `analyse`, which is how `validate`,
`build`, `submit` and `status` are kept away from the engines. SLURM commands go through a separate function that accepts only
`sbatch`, `squeue`, `sacct` and `scancel`.

## Method plugins

A package under `methods/` whose `__init__.py` defines `PLUGIN`. The registry discovers them; `name` must equal the folder
name. Names starting with `_` are private (hidden from `mdjobs methods`).

| attribute or method | required | purpose |
|---|---|---|
| `name`, `version`, `engines`, `config_model` | yes | identification and YAML schema |
| `stages(job)` | yes | the list of stage objects |
| `identity(job)` | yes | `{"fields": {...}, "files": [...]}` |
| `outputs(job)` | yes | `OutputSpec`: restart, results and excluded patterns (drives staging) |
| `validate(job, machine)` | no | list of `Issue` |
| `build(job, workdir)` | no | write `inputs/` |
| `external_inputs(job)` | no | files outside the job directory that staging copies to scratch (stages open them with `ctx.local`) |
| `progress(workdir)` | no | default: first stage not done |
| `cli()` | no | a typer app mounted as `mdjobs analyse <name>` |

## Stage types (`core/stages.py`)

| class | behaviour |
|---|---|
| `EngineStage` | one engine call; done marker; optional result handler (done, retry, fail) and watchdog |
| `SegmentedStage` | repeats an engine stage up to a total length |
| `CheckpointedStage` | one long run resumed from restart files; returns exit 4 on a wall-time stop |
| `GenerateStage` | Python that writes files (`always_run`: again while later stages have work) |
| `CheckStage` | returns `Pass`, `Stop` or `Extend`; the verdict is cached against a fingerprint |
| `ProbeStage` | tries candidates and stores the first that works |
| `MultiWalkerStage`, `ArrayStage`, `DriverStage` | declared only: `validate` and `run` refuse them |

The runner skips stages that report themselves done, inserts the stages of an `Extend` before the check (at most 50 times),
records everything in `state.json` and returns the first non-zero result.

## Engine adapters

An `EngineAdapter` gives `available()` (static checks), `preflight(ctx)` (inside the job), `call(op, params, ctx)` returning an
`EngineCall`, `env()` and `wall_time_stop(result, ctx)`.

| adapter | operations |
|---|---|
| `amber` | `pmemd`, `cpptraj` |
| `gromacs` | `version`, `grompp`, `mdrun`, `probe`, `convert-tpr`, `extract-tpr`, `trjconv` |
| `mock` | used by `_template` |

A capability such as `gromacs_plumed` uses the adapter before the underscore.

## Tests

```bash
pip install -e '.[dev]'
pytest -q                  # mock engines only
ruff check src tests && ruff format --check src tests
```

- `tests/conformance/` runs for every registered method: examples validate, build is deterministic, a full mock run, kill and
  resume, identity refusal and extension, the staging whitelist, progress, the method card, no engine call during `validate` and
  `build`, and a staged interrupted run. Per-method hints are in `methods/<name>/conformance.yaml`.
- `tests/golden/` holds outputs captured from the legacy helper scripts; `tests/test_legacy_untouched.py` checks the legacy
  folders did not change.
- `tests/mocks/` are the stand-in engines.

## Starting a new method

```bash
mdjobs dev new-method NAME --engine mock|amber|gromacs|gromacs_plumed --kind engine|segmented|checkpointed|generate-check|probe|all
```

It copies `methods/_template`, keeping the parts the chosen kind needs, and adds a test stub. The copied stages call the mock
engine's operations, so with another engine you replace them with blocks. Write the method card (`METHOD.md`) first.

Shared preparation lives in `blocks.amber.equilibration` (01–07 and gate) and `blocks.gromacs.stages` (`preparation_chain`,
`start_files_stage`, `plumed_stages`). There is no generic `prepare:` YAML key.

After changing any job model, regenerate the key list with `mdjobs dev yaml-reference`.
