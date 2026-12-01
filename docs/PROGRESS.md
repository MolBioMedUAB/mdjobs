# Progress

One section per milestone (CLAUDE.md §10). Stop for user review after each.

## M0 — core, template method, conformance suite, golden capture (implemented; interfaces approved)

Plan approved by the user on 2026-11-30 (decisions 1–7 of the plan accepted as proposed). Committed as `491ef4f`.

Review decisions by the user (2026-11-30): the interface differences marked **Δ** below are approved and CLAUDE.md §3 now
describes them; DEVIATIONS rows 19–21 are decided; `--allow-config-change` keeps rewriting `identity.json`; a host that matches
no detect rule stays an error. No independent code review has been run.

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
- The golden numbers of `gamd_reweight` come from numpy 2.5.5 (recorded in `MANIFEST.json`); so the golden check lets its decimal numbers differ by one unit in the last printed digit (user decision); every other tool is byte-exact.

### Not in M0 (by design)

`submit`, `status`, `clone`, `convert`, `analyse` subcommands; `core/slurm/*` and `submit.sbatch`; Jinja2; real engine adapters;
`.claude/skills/new-method`; `docs/yaml_reference.md`; the `gate.window_ns > md.prod_ns + gate.extend_ns` check (it belongs to the Amber methods, M2).

### DEVIATIONS rows added (all *decided*)

19 signals (SIGTERM → exit 4 for checkpointed stages, else 1), 20 `build` on an existing directory (hand edits kept, `--force` backs them up), 21 cached gate verdicts keyed by fingerprint.

### Open questions for the user

None. Decided on 2026-11-30: `gamd_reweight` goldens tolerate the last digit; the old `cluster`/`profile` wording now says `machine`; the
`gate.window_ns` check goes into the Amber methods (M2); the M0 commit gets an independent review before M1 is planned.

## M0 review (2026-11-30)

An independent read-only review of `491ef4f` returned "changes required". The reviewer ran nothing; the "reproduced" column is
a later check in temporary directories. Not covered by the review: `tests/core/`, the template scenario tests and most of the golden capture.

| # | where | problem | reproduced |
|---|---|---|---|
| 1 | `core/stages.py` SegmentedStage, `methods/_template` | a short last segment counts as full once done: 2+2+1 raised to 6 runs nothing, progress says 6/6 (legacy `run_prod` skips by `.done` too) | yes — **ask the user** |
| 2 | `core/stages.py` GenerateStage | `always_run=True` is never "done": progress never finishes | yes |
| 3 | `core/stages.py` StageContext.run | `EngineAdapter.env()` is never applied to the child | yes |
| 4 | `core/jobdir.py` build | `--force` with a new identity keeps old done markers/results, which are then reported as the new job's; hand-edited `job.yaml` is overwritten without backup | yes — **ask the user** (old results); backup is a plain fix |
| 5 | `core/state.py` is_job_active | a `running` record from another host blocks `build` forever, even with `--force` | by reading — **ask the user** (override) |
| 6 | `core/runner.py` | a second `run` on an active directory starts anyway; running is marked only after preflight | yes (suggested: an flock held by the runner) |
| 7 | `core/runner.py` smoke | `dryrun/inputs` is stale on a second smoke; `--smoke --allow-config-change` rewrites the real `identity.json` | yes, both |
| 8 | `core/machines.py` placeholders | an unset `$DATA` builds a literal `$DATA` folder under the YAML directory | yes |
| 9 | `tests/helpers.py` snapshot | drops every `*.log` and dot-file, so conformance 4/6 miss e.g. `*.gamd.log`, `.prod_done` | by reading |
| 10 | `tests/conformance/checks.py` | defaults inside `Optional[Model]`/`list[Model]` are not checked; missing hints are skipped silently | yes (defaults) |
| 11 | `core/proc.py`, `core/stages.py` watch | an exception in the watchdog callback silently ends the watcher; the callback gets no `ctx` | yes — callback signature change: **ask the user** |
| 12 | `core/stages.py`, `core/proc.py` | a stop request does not prevent the next segment launch; the signal handler can deadlock on a non-reentrant lock | by reading (lock type confirmed) |
| 13 | `core/jobdir.py` | non-atomic input install; manifest written only at the end | by reading |
| 14 | `scaffold.py` | overwrites an existing `tests/methods/<name>/test_<name>_scenarios.py` | yes |

### Fixed (no shared signature changed; regression tests in `tests/core/test_review_fixes.py`)

2, 3, 4 (backup part), 6, 7, 8, 9, 10, 11 (exception part), 12, 13, 14. After the decisions below: `pytest -q` 184 passed;
`ruff check src tests` clean; legacy folders unchanged.

Behaviour that is new with these fixes:
- A lock file `.mdjobs.lock` (smoke: `.mdjobs.smoke.lock`) appears in the job directory (DEVIATIONS 23, proposed).
- Each smoke run starts fresh; the previous `dryrun/` moves to `.replaced/dryrun-N` (DEVIATIONS 22, proposed).
- `inputs/MANIFEST.sha256` now also records `job.yaml` and `job.resolved.yaml`, so edits to them are warned about and backed up.
- A `{home}`/`{data}`/`{scratch}` placeholder whose `$VAR` is unset on the build host is now an error.
- A watched engine whose watchdog check raises keeps being watched; the error is logged once.
- A stage signalled while its engine runs is still discarded and re-run (an engine may exit 0 on SIGTERM with partial output).
- Several engines in one method: their `env()` dictionaries are merged in name order.

Known limitation: `build` checks the lock but does not hold it, so a run started during the build is not stopped.

### Decided by the user (2026-11-30) and implemented

- 1: keep the legacy segments; record each segment's length in `state.json`, warn, report the length actually simulated
  (`SegmentedStage.simulated()` / `shortfall()`; M2 plugins should use `simulated()` in `progress()`). Without `state.json` the
  planned length is assumed. DEVIATIONS 24.
- 4: `build --force` over another identity moves the old run to `.replaced/run-N/`. DEVIATIONS 25.
- 5: `build --clear-stale`. A lock held on another node is only seen if the filesystem shares flocks, so the `squeue` check is
  the user's responsibility. DEVIATIONS 26.
- 11: `EngineStage.watch` is now `(interval_s, fn(ctx, proc) -> bool)`. This is a stage-interface change: rule 7 asks for it
  in its own commit.

### Noticed, not changed

- The repository sits in iCloud-synced `Documents`, and macOS had evicted many files (`ls -lO` shows `dataless`): 274 of 448 files
  in `.git`, most of `.venv`, `docs/ADDING_A_METHOD.md`. Commands that read them stall for minutes and look hung.

- `core/state.atomic_write_text` creates files with mode 0600 (from `mkstemp`): `job.yaml`, `state.json`, done markers and others are
  not group-readable on a shared cluster.
- A literal `$VAR` written directly in a job YAML path (not through a placeholder) is not expanded and creates a folder with that name.

## M1 — Amber blocks (implemented, awaiting review)

Plan approved by the user on 2026-11-30, with: GaMD 09/10 inputs written at build; shared 01–07 templates in
`blocks/amber/templates/`; `prod_ns` and `seg_ns` whole numbers. DEVIATIONS 22 and 23 accepted. Nothing is committed.

### What exists

| area | files |
|---|---|
| adapter | `engines/amber.py` (pmemd/pmemd.cuda argument order of the legacy driver, cpptraj, energy parser, preflight) |
| blocks | `blocks/amber/{config,topology,namelist,render,gate,sanity,stage,equilibration,segments,boost}.py`, `templates/{solution,membrane}/` |
| mocks | `tests/mocks/mock_pmemd.py` (deterministic port of the legacy mock + box/NaN/density knobs), `mock_cpptraj.py` |
| tests | `tests/blocks/amber/test_{parity,chain,units}.py`; `methods/ambertest/` is a test-only plugin composing the blocks |

No file in `core/` and no `MethodPlugin`/`Stage` signature changed. `boost.GamdSegments` subclasses `SegmentedStage` and overrides
`plan()`, because GaMD segment lengths (MD steps) are only known from the rendered inputs.

### For M2 (how the methods use the blocks)

`equilibration.equilibration_chain(AmberChain)` = 01–06, 07, gate; `boost.gamd_stages(chain)`; at build `render.render_inputs` and
`boost.write_gamd_inputs`. M2 still has to add: `validate` (ranges, `mc` refused with GaMD, dt, `gate.window_ns > md.prod_ns +
gate.extend_ns`), the Amber identity fields, outputs/staging patterns, `progress()` (07 in ns via `simulated()`; GaMD segments are in steps).

### Verification

- Parity with golden: rendering, GaMD inputs, topology report and gate table are byte-identical.
- Ad-hoc comparison of legacy `run_MD.sh` against the blocks on the same mock engine (not a repository test; the real driver-parity
  test is M2): all `*.mdin`, the GaMD inputs and the engine argument sequence identical in 9 cases (solution, membrane, replica 3
  with `mc`, uneven segments with NPT GaMD, gate failure, gate extension, box restart, both smoke runs). On macOS the box-restart case
  needs the mock restart to be written a second after the mdin, because bash 3.2 `-nt` compares whole seconds; the port compares
  nanoseconds.
- **Not verified:** nothing has run on a real pmemd, pmemd.cuda or cpptraj (including `cpptraj -i`).

### DEVIATIONS rows added

27 (decided), 28–31 (**proposed**: no `rendered.env`; GaMD seeds/start after an extension and resubmission; GaMD equilibration without
`gamd-restart.dat` is repeated; cpptraj script file).

Final run for M1: `pytest -q` 274 passed; `ruff check` and `ruff format --check` clean; legacy folders unchanged.

### Decided by the user after M1

DEVIATIONS 28–31 accepted. The gate now reads finished `07_Prod` segments only (row 32): in `run_MD.sh`, a job killed during a
gate-extension segment could be resubmitted, gate on the partial segment and pass. Commit in parts; independent review of M1.

## M1 review (2026-11-30, night)

Independent read-only review: "approve with notes" (it ran no code and did not cover `proc.py`, identity/build or test quality).
Fixed, each with a test: GaMD segment lengths read dt/ntave from `10_GaMD_Prod.in` (they came from 07/09); the gate cache is keyed
on the data (a segment run again is gated again); leftover restart/output of an earlier attempt is rejected; a NaN density fails;
`$VARS` in `amber_home` expand. For M2: `dens_chunks` and `chunked_stages` belong to the identity (changing them mid-run changes
restart chaining; legacy did not refuse).

Also: golden `stderr` made independent of the checkout location (the golden test failed in any other folder).

## M2 — methods `cmd` and `gamd` (implemented overnight, 2026-11-30)

| area | files |
|---|---|
| shared | `blocks/amber/job.py`: job blocks, validate, build, identity, outputs (the new Amber staging whitelist), progress in ns |
| methods | `methods/{cmd,gamd}/`: plugin, config, stages, METHOD.md (every default with provenance), examples (solution, membrane), conformance hints |
| tests | `tests/methods/gamd/` (scenarios A-L, driver parity with `run_MD.sh`, 9 cases), `tests/methods/cmd/`, conformance for all three methods |

- Examples ship a tiny placeholder topology; `conformance.yaml` gained a `quick` key (reductions applied before mock runs).
- Driver parity: `*.mdin`, GaMD inputs and engine calls identical to `run_MD.sh` (solution, membrane, `cmd` with replica 3 and mc, uneven
  segments with NPT, gate failure, gate extension, box restart, both smoke runs).
- `cmd` has no `long:` block yet (M7). DEVIATIONS 34-36. Nothing run on a real engine.

### M2 review (read-only, partial coverage: no tests run by the reviewer) — "approve with notes"

Fixed, each checked first, with a regression test:
- `gate.window_ns` longer than `md.prod_ns` (but within `prod_ns + extend_ns`) passed `validate` although the first gate check then
  stops with exit 3 (legacy arithmetic, kept). `validate` now warns. **Open question:** should it refuse? (CLAUDE.md §4 words the
  refusal as `window_ns > prod_ns + extend_ns`.)
- `md.cpu_stages` naming a GaMD stage gave a false "no stage starts with" warning.
- `build --force` over another identity was refused when the old run had other GaMD boost settings, although `--force` moves that
  run aside.
- cpptraj lookup was not the legacy order (PATH before `$AMBERHOME/bin`).

## M3 — OPES on GROMACS + PLUMED (implemented overnight, 2026-11-30/12-01)

| area | files |
|---|---|
| engine | `engines/gromacs.py`: legacy argument order, start-up check with the GLIBCXX retry, PLUMED support, `-maxh` stop |
| blocks | `blocks/gromacs/` (config, mdp, grompp policy, stages, topology, site report), `blocks/plumed/` (CVs, biases, writer, MOLINFO, helix preset) |
| method | `methods/opes/`: `start.mode` full or from_state, METHOD.md, two examples on placeholder inputs |
| tests | mock gmx; preset byte-identical on all successful `make_plumed` golden cases; driver parity with `run_opes_gmx.sh` (6 cases); scenarios; conformance |

- No change to `core/` or the stage interfaces (the GROMACS stages subclass the core stage types).
- Behaviour that differs from legacy: DEVIATIONS 37-47, all **proposed**, awaiting the user.
- Not done: the general `plumed: {cvs, bias, print}` job block (CLAUDE.md §5); only the `opes:` helix shorthand exists.
- Known limit: `mdjobs machine --check` reports `engines.gromacs.gmx` given as a command line ("srun -n 1 gmx_mpi") as
  MISSING (core, needs approval to change).
- Nothing run on a real engine. First real-engine checks: `gmx --version` PLUMED line, `--smoke` on mirfakts, a wall-time
  stop and resume, and a production extension with `convert-tpr`.
- Corrected during the night: a first note claimed the legacy pipeline could skip cut-off stages. The GROMACS 2026 source
  shows that it cannot (final coordinates are written only after the last step).

### M3 review (read-only, partial coverage: 8 files read, no tests run) — "approve with notes"

Fixed, with regression tests: the recorded `prod.tpr` length ignored a hand-edited `prod.mdp` (a later extension was then
wrong); a `from_state` job could not run once its source folder was moved; three narrow kill/rounding cases (extension record,
unchecked tpr, lengths with more than 6 digits). Not reviewed by it, covered only by tests: parity of mdp/grompp/PLUMED
output with the legacy driver.

## M4 — submit, status, staging (implemented overnight, 2026-12-01)

| area | files |
|---|---|
| core | `core/slurm/{sbatch,queue,submit,staging}.py`, `core/status.py`, `core/clone.py`; `proc.run_scheduler` (only sbatch, squeue, sacct, scancel); runner `Hooks.on_usr1`, records `SLURM_JOB_ID`; `build` writes `submit.sbatch` and `logs/` and asks squeue |
| CLI | `submit` (`--chain`, `--smoke`, `--print`), `status` (`--json`), `clone --replica`, `run` stages through scratch and auto-resubmits |
| tests | `tests/core/test_slurm.py` (fake sbatch/squeue/sacct), `tests/core/test_staging.py`, conformance 10 (staged, killed, resumed) for every method |

- Not done: SLURM arrays (`ArrayStage` is still an interface; no method uses one).
- `submit.sbatch` was first built in plain Python; moved to Jinja2 on 2026-12-01 (same output): DEVIATIONS 48.
- Nothing submitted to a real SLURM. First checks on a cluster: `mdjobs submit --print`, read `submit.sbatch`, then a
  `--smoke` submission; on csuc, a staged job with `results_to` data and a short `--time` to see USR1 copy the results.

### M4 review — "changes required" (read 8 files, ran no tests), all findings fixed with regression tests

Two blockers: a separate results folder carried no owner, so a job could continue another run's files after `build --force`;
a staged job's id reached the job directory only at the first copy-back, so `build` could treat a running job as stale.
Also fixed: failed copies were ignored; SIGUSR1 outside the run killed the process; removed files were retired on a single
listing and could overwrite earlier retired copies; done markers could arrive before their data; `submit` and auto-resubmit
read "squeue did not answer" as "nothing queued"; workdirs with spaces produced a broken batch script; ids recorded during a
chain could be lost.

## M5 — analysis subcommands (implemented overnight, 2026-12-01)

| area | files |
|---|---|
| ports | `blocks/analysis/{reweight,opes_weights,blocks,frames,cpptraj,jobs,runtime}.py`; `methods/{gamd,opes}/analysis.py` |
| CLI | `mdjobs analyse gamd reweight-prep|reweight-pmf`, `opes colvar|blocks|frames`, `cpptraj PRESET`; `--nice`, `--detach` |
| tests | reweighting against every legacy golden case; COLVAR, block summary and frame selection byte for byte against the legacy scripts; cpptraj presets and frame extraction on mock jobs |

- `--cv2` (2D half-versus-half surface) is new; its numbers have no legacy reference.
- The ported files keep the legacy code (two ruff codes are ignored for `reweight.py`).
- `core/proc.py` gained an `analyse` phase, stdin for gmx group choices and the detached start (DEVIATIONS 58).
- Needs the `[analysis]` extra (numpy; matplotlib optional) on the machine that analyses.

## M7 — `cmd` long stage (implemented overnight, 2026-12-01)

| area | files |
|---|---|
| block | `blocks/amber/long.py` (segments from the last 07 restart, HMR topology, seeds continue the stage counter) |
| method | `cmd` 1.1: `long:` block (on by default), `methods/cmd/templates/{solution,membrane}/08_Long.in`, examples |
| tests | solution input byte-identical to `md_pipeline/08_Long.in` (with mc); 08 engine calls and mdin as `md_pipeline/run_MD.sh`; scenarios; conformance |

- Done before M6 (`convert`): `parmed` and `scipy` are not installed here, so M6 could not be tested.
- Membrane `08_Long.in` is unvalidated (CLAUDE.md §12): `validate` warns. Smoke-run both on a real engine.
- `long.enabled` is true by default (CLAUDE.md §5): a `cmd` job without `long.prmtop_hmr` now fails `validate`.

## M6 — convert (implemented overnight, 2026-12-01)

| area | files |
|---|---|
| ports | `convert/amber2gmx.py`, `convert/check_topology.py` (legacy code, residue names as options) |
| CLI | `mdjobs convert amber2gmx|check-topology` |
| tests | outputs identical to the legacy scripts, using stand-ins for `parmed` and `scipy.interpolate` |

- **Not verified:** ParmEd and scipy are not installed on this machine. Run one real conversion (AmberTools environment) and
  `check-topology` on it before relying on it; compare with a topology made by the legacy script.
- `analysis.py` duplicate registration in `cli.py` (added in M5 next to the M0 one) removed here.

### M5-M7 review — "approve with notes" (partial coverage: reading budget), findings fixed with tests

07 could be extended after `08_Long` had started (now refused, DEVIATIONS 62); a failed first 08 segment locked the job to its
HMR file; `build --force` could be blocked by the old run's HMR record; `blocks` and `frames` crashed on a half-written last
COLVAR line; `--help`/`--print` were detached on machines with `analysis.detach`; added warnings for a topology that does not
look repartitioned and for a conversion with no metal residue found. Not reviewed: `check_topology` port, adapter argv for
`trjconv`, CLI wiring.

## After M7 (2026-12-01)
- User decisions applied: OPES barrier default 100; staged results go to `paths.data` when the machine has one; the
  overnight deviations marked decided; `submit.sbatch` rendered from a Jinja2 template.
- `docs/DESIGN_array_stage.md`: proposal for SLURM job arrays, waiting for approval.
- General `plumed:` block, part 1 (distance, coordination, torsion, rmsd, gyration, alpharmsd; OPES explore/metad, walls,
  restraints). Mock engine only. Part 2 (well-tempered
  metadynamics, moving restraints) added the same day. Still to do: path CVs and funnel.
- 2026-12-01: the user approved the `core/` changes of M4, M5 and this day (CLAUDE.md rule 7).
- 2026-12-01: the user accepted DEVIATIONS rows 64-67 as decided.
- 2026-12-01: package documentation written from the code (docs/user_guide, machines, methods, analysis, architecture).
- 2026-12-01: OPES membrane systems: `system.type: membrane` (semi-isotropic density, calpha, equil; DEVIATIONS 68). The user confirmed the values; not run on a real membrane system. Solution is unchanged.
