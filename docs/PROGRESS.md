# Progress

One section per milestone (CLAUDE.md §10). Stop for user review after each.

## M0 — core, template method, conformance suite, golden capture (implemented, awaiting review)

Plan approved by the user on 2026-11-30 (decisions 1–7 of the plan accepted as proposed). Nothing is committed.

### What exists

| area | files | notes |
|---|---|---|
| packaging | `pyproject.toml`, `.gitignore`, `examples/machines.example.yaml` | hatchling; console script `mdjobs`; extras `analysis`, `convert`, `dev`; ruff (line 120; E,F,W,I,B,UP) |
| core | `core/{errors,log,state,proc,stages,plugin,registry,config,machines,identity,jobdir,runner}.py` | `core/slurm/` is M4; `errors`, `log`, `jobdir`, `stages` are additions to the §3 tree |
| engines | `engines/{__init__,base,mock}.py` | `EngineAdapter` ABC + mock adapter; `amber`/`gromacs` adapters arrive with M1/M3 |
| blocks | `blocks/tokens.py` | `@TOKEN@` rendering with the hard error on unresolved tokens (shared by every engine) |
| template method | `methods/_template/{__init__,plugin,config,stages}.py`, `templates/`, `METHOD.md`, `examples/`, `conformance.yaml` | one stage of every runnable type on the mock engine; marker comments drive `--kind` |
| CLI | `cli.py`, `scaffold.py`, `__main__.py` | `validate`, `build`, `run`, `machine [--check]`, `methods [--all]`, `dev new-method`; `analyse <method>` is mounted from `MethodPlugin.cli()` |
| mock engine | `tests/mocks/mock_engine.py` | deterministic; refuses to run unless `MDJOBS_PHASE=run`; knobs `MOCK_LOG`, `MOCK_FAIL_LABEL`, `MOCK_WALLTIME_UNITS`, `MOCK_REJECT_VARIANTS`, `MOCK_KILL_PARENT` |
| conformance | `tests/conformance/` (`checks.py` + tests 01–09) | parametrized over the registry, `_template` included |
| other tests | `tests/core/`, `tests/methods/_template/`, `tests/test_golden_integrity.py`, `tests/test_legacy_untouched.py` | see "Tests" |
| golden capture | `tests/golden/capture_golden.py`, 53 cases in `tests/golden/<tool>/<case>/`, `MANIFEST.json`, `tests/fixtures/legacy/` | legacy helpers run with `python -B`; matplotlib stubbed so no PNG is written |

### Interfaces as built (differences from the approved plan are marked **Δ**)

- `MethodPlugin`: `name, engines, config_model, version, config_key` and `validate, build, stages, identity, outputs, progress, cli`.
  `config_model` covers all of a method's top-level keys; the registry builds `create_model(JobBase + config_model, method=Literal[name])`.
  `identity()` returns `{"fields": {...}, "files": [paths]}`; the core hashes the files into `identity.json`.
  `progress()` has a default (first stage whose done test fails); `validate`, `build` and `cli` default to no-ops.
- Stage types (`core/stages.py`, re-exported from `core/plugin.py`): `EngineStage`, `SegmentedStage`, `CheckpointedStage`, `GenerateStage`,
  `CheckStage`, `ProbeStage`; `MultiWalkerStage`, `ArrayStage`, `DriverStage` are interfaces only (`reserved = True`; `run` raises; `validate` and the runner refuse them).
  Support types: `StageContext`, `StageResult`/`Status`, `Marker`, `Decision` (`on_result` may answer DONE, FAIL or RETRY with a new call), `Pass/Stop/Extend`.
- **Δ** `EngineAdapter.call(op, params, ctx) -> EngineCall` replaces the planned `argv(call, ctx)`: the adapter returns the whole call (argv, env, log file, label).
  Also in the ABC: `capability`, `available()`, `preflight(ctx)`, `env()`, `wall_time_stop(result, ctx)`, `parse_energies(path)` (raises until M1).
- **Δ** The template's plugin class lives in `methods/_template/plugin.py`; `__init__.py` only does `PLUGIN = ToyPlugin` (CLAUDE.md §3 says `__init__` holds PLUGIN and nothing else, which leaves no place for the class).
- **Δ** The discriminated union over `method` exists (`registry.job_adapter()`, for schema generation), but `load_job` validates against the one per-method model, which gives error paths without a union-tag prefix. The models are built lazily, not at import time, so tests can register extra methods.
- **Δ** `--force` saves hand-edited inputs under `.replaced/<file>.<sha8>` (the plan said `inputs.replaced/`).
- `CheckStage` caches both verdicts in `state.json` under the check's `fingerprint` (the plan described the stop case).
- Runner: identity is compared with the stored `identity.json` at every start (topology sha256 and fields recomputed from `job.resolved.yaml`); `--allow-config-change` rewrites `identity.json` with the new values.

### Tests

`pytest -q`: 135 passed in about 34 s; `ruff check src tests` is clean. Nothing in `gamd_pipeline/`, `md_pipeline/` or `opes_pipeline/` changed.
- Conformance 1–9 for `_template`, plus the same checks (1, 2, 3, 5, 6, 7, 8, 9) for freshly scaffolded methods of every `--kind`.
- Conformance 4 kills the runner between stages (in-process hook) and with a real SIGKILL right after every engine call (the mock kills its parent).
- Conformance 6 covers the whitelist (restore only whitelisted files + inputs, then everything is skipped and the files are identical). The staged-run half needs `core/slurm/staging.py` and is **deferred to M4**.
- Golden: `test_golden_integrity` re-runs all 53 legacy cases and compares byte for byte; `test_legacy_untouched` asserts `git status` is clean for the three legacy folders.

A bug found by the SIGTERM tests and fixed: a blocking `waitpid` in the main thread is not interrupted when a signal lands on another thread
(the watchdog, or a test helper), so a Python-level handler ran only after the engine ended. `core/proc.py` now waits in 0.25 s slices.

### Environment notes

- `.venv/` is gitignored. Python's own networking hangs on this machine while curl works, so the wheels were fetched with curl and installed with `pip --no-index`.
- On this machine the editable-install `.pth` file gets the macOS `hidden` flag and Python then skips it. `pytest` therefore uses `pythonpath = ["src"]`; when running `python -m mdjobs` by hand use `PYTHONPATH=src`. A normal `pip install -e .` elsewhere is not affected.
- The golden numbers of `gamd_reweight` come from numpy 2.5.5 (recorded in `MANIFEST.json`); a different numpy/BLAS could differ in the last printed digit.

### Not in M0 (by design)

`submit`, `status`, `clone`, `convert`, `analyse` subcommands; `core/slurm/*` and `submit.sbatch`; Jinja2; real engine adapters;
`.claude/skills/new-method`; `docs/yaml_reference.md`; the `gate.window_ns > md.prod_ns + gate.extend_ns` check (it belongs to the Amber methods, M2).

### DEVIATIONS rows added (all *proposed*)

19 signals (SIGTERM → exit 4 for checkpointed stages, else 1), 20 `build` on an existing directory (hand edits kept, `--force` backs them up), 21 cached gate verdicts keyed by fingerprint.

### Open questions for the user

See the final report of this session; they are repeated in the M0 summary message.
