# CLAUDE.md — `mdjobs`: YAML-driven configuration, submission and monitoring of MD jobs

## 1. What this repository is

A Python package and CLI that take **one YAML file describing one job** (one system, one method, one replica) and:
validate it, build a ready-to-run job directory, submit it to SLURM, run it on the compute node, report status, and
analyse the results. It replaces three script pipelines that exist and are partly validated on real hardware:

| method key | engine | legacy source (reference, read-only) |
|---|---|---|
| `cmd`  | Amber pmemd / pmemd.cuda | `gamd_pipeline/` (stages 01–07, gate) + `md_pipeline/` (08_Long, 4 fs HMR) |
| `gamd` | Amber pmemd.cuda | `gamd_pipeline/` (01–07, stabilization gate, 09_GaMD_Equil, 10_GaMD_Prod) |
| `opes` | GROMACS 2026 + PLUMED 2.10 | `opes_pipeline/` (em1 … unbiased, OPES-explore production; 1D or 2D helicity CVs) |

The legacy logic is **ported into Python modules**, not wrapped. The legacy folders are the behavioral specification.
`docs/LEGACY_SPEC.md` condenses that specification and lists the known inconsistencies. **Read the section for a
protocol in `docs/LEGACY_SPEC.md` and the legacy files it cites before writing or changing code for that protocol.**

Scientific context: ALOX5 (5-lipoxygenase), with an MCPB Fe site and Ca2+ ions, in solution and in a membrane. FLAP and
the ALOX5/FLAP complex come later. The code must therefore be system-agnostic. ALOX5 specifics such as the Fe-site
report or the MCPB net-charge warning become optional, YAML-configured hooks.

## 2. Non-negotiable rules

1. **Never modify, move or delete anything in `gamd_pipeline/`, `md_pipeline/` or `opes_pipeline/`.** They are the
   reference for parity tests. (`md_pipeline/` also contains run debris such as `mdinfo`, `sander.stdout` and `test_min.*`: ignore it.)
2. **Behavioral parity first.** Every default, file name, stage name, seed formula, restraint mask, namelist key and
   PLUMED line must reproduce the legacy output unless the change appears in `docs/DEVIATIONS.md` with its reason.
   Several defaults are agent-chosen and not yet confirmed by the user (310 K, Berendsen barostat, GaMD window
   arithmetic, sigma0 = 6, NVT GaMD, gate tolerances, OPES BARRIER). Keep them as they are and do not "improve" them silently.
3. **Ask the user before** changing a physical or numerical default, adding a stage, changing an output file name,
   or touching anything listed under §12 "Still open".
4. **`validate`, `build`, `submit` and `status` never execute an MD engine** (no `gmx`, `pmemd` or `cpptraj`). On the HPC
   login node `gmx_mpi` crashes with *Illegal instruction*, and it is a different, CPU-only build. Engine probing
   (the PLUMED variant probe, the GROMACS preflight) happens only inside the job, in `mdjobs run`.
5. **Never overwrite or delete user data.** `build` refuses a non-empty job directory that was built from a different
   identity (§6), unless the user passes `--force`. Never touch a job directory whose job is queued or running
   (check `state.json` and `squeue`).
6. **The user edits generated files by hand on the cluster** (one-line `sed` edits of inputs or sbatch scripts).
   Generated files must therefore be plain, commented and readable. The runner uses `inputs/` as it finds it, never
   re-renders it silently, and warns (`[warn] hand-edited: …`) when an input's sha256 differs from the one recorded
   at build time.
7. **Core stability.** `core/` and the `MethodPlugin`/`Stage` interfaces change only with explicit user approval and
   a separate commit with tests. A method that needs a core change stops and proposes it first (§3.5).
8. No network access at run time. No secrets in files. Tests never run real engines.

## 3. Architecture: a small core, reusable building blocks, one plugin per method

The package will keep growing with new methods: Pep/PPI-GaMD, substrate entry from the membrane to the active site,
other conformational-exploration methods, and new PLUMED CVs and biases. Adding a method must therefore be routine:
**a new folder under `methods/`, built from existing blocks, that passes the generic conformance tests, with no edits
to the core.** The three current protocols are implemented as plugins in exactly the same way. They prove the design,
and the core gets no special case for them.

```
pyproject.toml                       # hatchling; console script `mdjobs = mdjobs.cli:app`
src/mdjobs/
  cli.py                             # typer app; method-specific subcommands come from MethodPlugin.cli()
  scaffold.py                        # `mdjobs dev new-method`: copies methods/_template, prunes it by --kind
  core/                              # knows NOTHING about specific methods
    registry.py                      # method registry: name -> MethodPlugin; discovery of src/mdjobs/methods/*; job models:
                                     #   one per method, built on first use; job_adapter() = discriminated union on `method`
    plugin.py                        # MethodPlugin base class + Issue/OutputSpec/Progress types; re-exports the stage types
    stages.py                        # Stage types (§3.2), StageContext, StageResult, Marker, Decision, verdicts
    jobdir.py                        # build, core validation, loading a built job directory
    errors.py  log.py                # exit codes + exceptions; the legacy log tags
    config.py                        # JobBase (schema, name, method, machine, replica, workdir, slurm, staging); YAML load,
                                     #   path resolution
    machines.py                      # machines.yaml schema + detection (§5): engines/modules, paths, python env, staging
    runner.py                        # generic loop over stages: skip/resume, state.json, signals, wall-time budget, exit codes
    state.py                         # state.json (atomic write: tmp + os.replace)
    proc.py                          # subprocess wrapper: logs argv/cwd/rc/timing to commands.log; shlex for machine-configured commands
    slurm/                           # sbatch.py (Jinja2), submit.py (chains, arrays), queue.py (squeue/sacct), staging.py
    identity.py                      # identity.json + sha256 of inputs; refusal logic
  engines/                           # one adapter per MD engine (§3.3)
    base.py  mock.py                 # EngineAdapter base class; the mock adapter (test machines only)
    amber.py  gromacs.py             # later: openmm.py
  blocks/                            # reusable, engine-aware building blocks; methods compose these
    tokens.py                        # @TOKEN@ rendering shared by every engine
    amber/      job.py (validate/build/identity/outputs/progress shared by cmd and gamd) config.py topology.py namelist.py render.py stage.py (one pmemd run) equilibration.py (01..07 chain)
                segments.py sanity.py gate.py boost.py (GaMD family; 09/10 inputs are written at build)
                templates/{solution,membrane}/ (the shared 01..07 inputs, byte-identical to legacy)
    gromacs/    topology.py mdp.py grompp.py equilibration.py (em1..equil chain) preflight.py site_report.py
    plumed/     cvs/ (alpharmsd, distance, gyration, rmsd, torsion, coordination, pathmsd, funnel, ...)
                biases/ (opes_explore, opes_metad, metad, walls, restraint, moving_restraint, ...)
                presets/ (helix_alpharmsd = legacy make_plumed.py output) writer.py variant_probe.py molinfo.py
    analysis/   reweight.py (GaMD cumulant/exp), opes_weights.py, blocks.py, frames.py, cpptraj.py
  methods/                           # ONE FOLDER PER METHOD; self-contained
    _template/                       # copied by `mdjobs dev new-method`; toy method, one stage of each runnable type (mock engine)
    cmd/  gamd/  opes/               # the three ported protocols
      __init__.py                    # imports the plugin class and sets `PLUGIN = <MethodPlugin subclass>`; nothing else
      plugin.py                      # the MethodPlugin subclass
      config.py                      # pydantic model for this method's YAML block(s)
      stages.py                      # stage list built from blocks (§3.2)
      templates/                     # engine input templates owned by this method (@TOKEN@ format); shared ones live in blocks/
      analysis.py                    # optional: `mdjobs analyse <method> ...` subcommands
      METHOD.md                      # the method card (docs/ADDING_A_METHOD.md §1): science, defaults + provenance, validation
      examples/*.yaml                # at least one example per supported variant
  convert/amber2gmx.py, convert/check_topology.py     # extras: parmed, numpy, scipy
tests/
  conformance/                       # generic tests run automatically for EVERY registered method (§3.4)
  methods/<name>/                    # method-specific scenarios and golden files
  mocks/mock_pmemd.py mock_gmx.py    # mock engines; a new engine adapter ships its mock
  fixtures/  golden/
docs/LEGACY_SPEC.md  docs/DEVIATIONS.md  docs/ADDING_A_METHOD.md  docs/yaml_reference.md (generated)
.claude/skills/mdjobs-new-method/SKILL.md   # the /mdjobs-new-method workflow for Claude Code
machines.yaml (the user's, at the repo root; examples/machines.example.yaml for tests)
```

### 3.1 Plugin contract (`core/plugin.py`)
```python
class MethodPlugin:
    name: str                      # YAML `method:` value, e.g. "gamd", "funnel_opes"
    engines: set[str]              # engines it can run on, e.g. {"gromacs"}; checked against the machine's capabilities
    config_model: type[BaseModel]  # all top-level keys the method adds (system, md, gate, gamd, ...); composed with JobBase
    config_key: str | None         # primary block key; default = name
    version: str                   # bump when outputs or defaults change; recorded in job.resolved.yaml
    def validate(self, job, machine) -> list[Issue]: ...         # no engine calls (rule 4)
    def build(self, job, workdir) -> None: ...                    # render inputs, copy start files
    def stages(self, job) -> list[Stage]: ...                     # declarative stage list (3.2)
    def identity(self, job) -> dict: ...                          # {"fields": ..., "files": [paths]}; a change refuses a rerun
    def outputs(self, job) -> OutputSpec: ...                     # result/restart patterns -> staging whitelist + status
    def progress(self, workdir) -> Progress: ...                  # for `status` (stage, ns done / total, verdicts)
    def cli(self) -> typer.Typer | None: ...                      # optional `mdjobs analyse <name> ...`
```
In YAML the selector key is `method:`, and `protocol:` is accepted as an alias. Unknown keys are errors. Each method's
block lives under its own key (`gamd:`, `opes:`, `funnel_opes:`, …). Common blocks (`system`, `md`, `sanity`, `slurm`,
`staging`) are defined by the core or by blocks and reused, never copied.

### 3.2 Stage model (what the generic runner executes)
A method returns a list of stages. The runner handles skip/resume, logging, state, signals and exit codes for all of them.

| stage type | what it is | examples |
|---|---|---|
| `EngineStage` | one engine call with declared inputs, outputs and done-marker | 01_Min, em1, heat |
| `SegmentedStage` | repeats an engine stage until a target length (ns), resumable per segment | 07_Prod_NNN, 10_GaMD_Prod_NNN, 08_Long |
| `CheckpointedStage` | one long engine run continued from checkpoints with a `-maxh` budget; returns 4 when the budget runs out | OPES prod, unbiased |
| `GenerateStage` | Python that writes inputs from earlier outputs | plumed.dat |
| `CheckStage` | Python verdict: pass, stop (exit 3) or extend a previous stage | stabilization gate, sanity windows |
| `ProbeStage` | short engine test whose result is stored and reused | PLUMED Gly/CV variant probe |
| `MultiWalkerStage` | N coupled walkers in ONE job (`gmx mdrun -multidir`, shared bias) | multiple-walker OPES/metaD, replica exchange, REST2 |
| `ArrayStage` | N independent windows/replicates as a SLURM array, then a gather step | umbrella windows, τRAMD replicates, SMD repeats |
| `DriverStage` | a controller that submits and monitors sub-jobs in rounds (reserved; design when first needed) | weighted ensemble, adaptive sampling |

Shared preparation is a block, not copy-paste. `blocks/amber/equilibration.py` (01–07 + gate) and
`blocks/gromacs/equilibration.py` (em1 … equil) are used by any method through
`prepare: {chain: amber_standard | gromacs_standard | none, from_state: <dir/files>}`. `from_state` starts from files
of a finished job of any method, with no cross-job dependency. It generalizes OPES `from_state`.

### 3.3 Engine adapters (`engines/`)
An adapter provides: preflight (inside the job only), `call(op, params, ctx) -> EngineCall` (argv, cwd, env, log file, label;
checkpoint/continue flags are params), wall-time detection, energy-output parsing (for sanity and gate), static
availability checks, its mock (`tests/mocks/`), and the capability name used in `machines.yaml` (`amber`, `gromacs_plumed`, …).
Done tests belong to the stages (`Marker`), not to the adapter. A method never builds engine command lines by hand.
PLUMED belongs to the GROMACS adapter (and any future OpenMM adapter). pmemd/pmemd.cuda has no PLUMED interface, so
`validate` refuses PLUMED blocks for Amber.

### 3.4 Conformance suite (`tests/conformance/`; the safety net that makes plugins cheap)
These tests are parametrized over the registry, so every method gets them automatically:
1. Every `examples/*.yaml` validates, and a typo in any key fails.
2. `build` is deterministic: building twice gives identical files.
3. A full mock run reaches exit 0, and every declared output exists.
4. Kill-and-resume after each stage gives the same final files as an uninterrupted run.
5. Changing an identity field is refused (exit 2). Changing a non-identity length extends the run.
6. The staging whitelist covers every declared restart file; a staged mock run restores and continues.
7. `progress()` reports a sensible stage and length at each point.
8. `METHOD.md` exists and every default in `config_model` is listed in its defaults table with a provenance.
9. No engine call during `validate` or `build` (the mocks fail if called outside `run`).

### 3.5 How a new method is added
Use the `/mdjobs-new-method <name>` skill in Claude Code, which follows `docs/ADDING_A_METHOD.md`:
1. Interview the user and write the method card.
2. **Stop for approval.**
3. Scaffold with `mdjobs dev new-method <name> --engine <e> --kind <stage pattern>`.
4. Compose existing blocks. Add new blocks only where needed.
5. Run the conformance suite plus method scenarios.
6. Add the examples and the docs.

If a method needs something the core cannot express (a new stage type, an engine feature), the change to the core is
proposed separately, approved by the user, and lands first, with its own tests, before the method.

### 3.6 Coverage check of the design against planned methods (not implemented; keep the core able to express them)

| method (examples) | engine | stage pattern | blocks needed |
|---|---|---|---|
| Pep-GaMD, PPI-GaMD, LiGaMD | Amber | amber_standard → Generate → Segmented | `blocks/amber/boost.py` variants with mask validation |
| Substrate entry, membrane → Fe site: funnel OPES/metaD, OPES on distance/path CVs, multiple walkers | GROMACS+PLUMED | from_state → Probe → Checkpointed or MultiWalker | CVs: distance, coordination, pathmsd, funnel; walls; multi-substrate selection |
| Steered MD + umbrella sampling along an entry path | GROMACS+PLUMED or Amber | from_state → Segmented (pull) → Array (windows) → gather | moving_restraint, restraint, WHAM/MBAR analysis |
| τRAMD (residence/entry kinetics) | engine support to be checked | from_state → Array (replicates) | to be designed |
| REST2 / replica exchange on a region | GROMACS+PLUMED | MultiWalker (`-multidir`, `-replex`) | partial tempering of the topology, exchange analysis |
| Weighted ensemble, adaptive sampling | any | Driver (rounds of sub-jobs) | reserved stage type |

Dependency layering:
- **Runner path** (`core/`, `engines/`, the non-analysis `blocks/`, `methods/*/stages.py`): stdlib + pydantic + PyYAML
  only, because it runs on compute nodes.
- `blocks/analysis/` and `methods/*/analysis.py`: numpy, with matplotlib optional (extra `[analysis]`).
- `convert/`: parmed, numpy and scipy (extra `[convert]`). A method needing other packages declares its own extra and
  imports them lazily.
- Jinja2 renders sbatch scripts only. Engine templates keep the legacy `@TOKEN@` format, with plain replacement and a
  hard error on any unresolved `@[A-Z_]+@`.

## 4. CLI

```
mdjobs validate JOB.yaml [--machine NAME]         # schema + files + topology/range checks; prints residue names at range edges;
                                                # refuses a method whose engine is not in the machine's capabilities, a
                                                # results_to the machine cannot provide, and gate.window_ns > md.prod_ns + gate.extend_ns
mdjobs build    JOB.yaml [--force] [--clear-stale]  # creates the job directory (§6); renders inputs; writes submit.sbatch
                                                # --force over another identity moves the old run to .replaced/run-N/;
                                                # --clear-stale ignores a leftover queued/running record (check squeue first)
mdjobs submit   JOB.yaml|DIR [--chain N] [--smoke] [--print]
                                                # build if needed, then sbatch; --chain N = N jobs chained afterany;
                                                # --smoke = legacy DRY_RUN (tiny version of every stage in DIR/dryrun);
                                                # --print = show the sbatch command(s) without submitting
mdjobs status   [DIR|JOB.yaml ...] [--json]     # table: job, method, machine, stage, progress (ns), last exit, SLURM id/state, age
mdjobs run      DIR [--smoke] [--allow-config-change]   # JOB-SIDE entry point, called by submit.sbatch (exec, so signals arrive)
mdjobs clone    JOB.yaml --replica 2-3              # writes JOB_rep2.yaml, JOB_rep3.yaml ({replica} in workdir is substituted)
mdjobs machine [--check]                        # detected machine, matching rule, paths, engines/capabilities (no engine calls)
mdjobs methods                                  # list registered methods, their engines, versions and example YAMLs
mdjobs dev new-method NAME --engine E --kind K  # scaffold methods/NAME from methods/_template (+ tests, METHOD.md stub)
mdjobs convert  amber2gmx|check-topology ...    # Amber -> GROMACS (opes_pipeline/helpers/amber2gmx.py, check_topology.py)
mdjobs analyse  <method> <subcommand> ...  e.g. gamd reweight-prep|reweight-pmf, opes colvar|blocks|frames; cpptraj PRESET  [--nice] [--detach]
```

Machine configuration and detection: see §5 (`machines.yaml`).

Exit codes of `mdjobs run`, unified across protocols. The legacy drivers used 3 for both cases.

| code | meaning | SLURM wrapper exit | chained jobs |
|---|---|---|---|
| 0 | all stages finished | 0 | exit at once (nothing to do) |
| 1 | error (engine failure, sanity failure, missing file) | 1 | rerun; normally fail again |
| 2 | configuration refused (identity changed, invalid job) | 2 | same |
| 3 | Amber stabilization gate failed or not evaluable; GaMD/08 not started | 3 | **exit 3 at once**: the gate verdict is stored in `state.json` and not re-run unless the config changed |
| 4 | wall-time budget reached, checkpoint written, resubmit to continue (OPES; legacy code 3) | 0 | continue; `auto_resubmit: true` resubmits itself |

## 5. YAML

A job file is **one job**. `schema: 1` is required. `method` selects the plugin and its pydantic model (`protocol` is accepted as an alias). Unknown keys are errors.
Relative paths resolve against the YAML file's directory. Units are part of field names (`_ns`, `_ps`, `_kj`) wherever
a bare number would be ambiguous. All defaults equal the legacy defaults, documented in `docs/LEGACY_SPEC.md`.

```yaml
# examples/gamd_solution.yaml
schema: 1
name: alox5_cyt_broken_gamd_rep1
method: gamd                   # any registered method: cmd | gamd | opes | ... (`mdjobs methods`)
machine: mirfakts              # optional; default = the machine mdjobs detects (§5 machine configuration)
replica: 1                     # Amber seeds: ig = replica*100000 + offset + stage ordinal
workdir: "{home}/md/alox5/cyt_broken/gamd/rep{replica}"
system:
  type: solution               # solution | membrane  -> templates/<type>/
  prmtop: ../build/alox5_sol.parm7
  inpcrd: ../build/alox5_sol.rst7
  protein_residues: 1-673      # backbone / CA restraint masks; CA masks are always restricted to this range (Ca2+ is also named CA)
  het_residues: 674-677        # restrained with the protein (Fe site, Ca2+), or "none"
  nsolute: auto                # last solute residue; auto = first water / monovalent ion - 1
md:
  temp_k: 310.0
  cut_a: 10.0
  barostat: berendsen          # default for ALL protocols (user decision, §12); mc allowed for cmd with a [warn], refused for gamd
  traj_ps: 100
  prod_ns: 250                 # 07 stage, 2 fs, in segments
  seg_ns: 25
  dens_chunks: 5
  chunked_stages: [Density]
  cpu_stages: []
  max_box_restarts: 5
  save_coords: true
  pdb_mask: null
sanity: {enabled: true, watch_s: 120, density_min: 0.90, density_max: 1.20}
gate:   {enabled: true, window_ns: 75, blocks: 6, extend_ns: 0}
gamd:
  mode: dual                   # dual(3) tot(1) dih(2) nb(4) dualnb(5); PPI-GaMD out of scope
  prod_ns: 500
  sigma0p: 6.0
  sigma0d: 6.0
  ie: 1
  cmd_aves: 10                 # ntcmd = 10 x ntave; ntave = 4 x NATOM rounded up to 10000
  eb_aves: 10
  prep_aves: 2
  ensemble: nvt                # nvt (default after a real NPT box blow-up) | npt
  start: null                  # restart file; default = last 07 segment
slurm: {time: "7-00:00:00", cpus_per_task: 8, gpus: 1, partition: null}   # null = machine default
```

`cmd` uses the same `system`, `md`, `sanity` and `gate` blocks, with the same defaults as `gamd` (gate on). It adds:
```yaml
long: {enabled: true, prmtop_hmr: ../build/alox5_sol_hmr.parm7, ns: 500}   # 08_Long, 4 fs, HMR, segments of md.seg_ns
```

`opes`:
```yaml
schema: 1
name: alox5_h2_2d_rep2
method: opes
machine: csuc
replica: 2                     # production ld-seed default = replica*100000 + 1 (setup_helix_cv_run.sh)
workdir: "{home}/md/alox5_cytosol/broken/opes2d/rep{replica}"
system:
  top: ../gmx/alox5.top        # self-contained (no #include of local .itp files)
  gro: ../gmx/alox5.gro
  ndx: ../gmx/alox5.ndx        # must contain System and Solute
  protein_atoms: auto          # auto = atoms before the first residue named in protein_end_resname
  protein_end_resname: FE1
  allowed_grompp_warnings: [net_charge]   # MCPB build: -0.1586 e
start:
  mode: from_state             # full (em1 -> prod) | from_state
  from_dir: ../opes1d/rep1     # from_state: needs <prefix>.gro, <prefix>.cpt, plumed_variant.txt
  prefix: unbiased
  mdp_from: source             # from_state: source (from_dir/mdp) | package
stages: {em1_steps: 3000, em2_steps: 10000, heat_ps: 100, dens_ps: 500, ca_ps: 1000, equil_ns: 5, unbiased_ns: 50}
prod:   {ns: 200, save_ps: 20, seed: auto, maxh: machine}
opes:
  cv1: {residues: 172-180}
  cv2: {residues: 185-193}     # omit for 1D
  barrier_kj: 100
  pace: 500
  sigma_min: 0.1
  r0_nm: 0.08
  colvar_stride: 500
  state_stride: 5000
  ee_residues: 172-198
  monitor_ranges: [172-198, 176-189]
  monitor_windows: 172-198
engine: {plumed_num_threads: 1, gpu_flags: "-nb gpu -pme gpu", maxwarn: 0}
staging: {results_to: home, archive_to: same, need_mb: 1000, auto_resubmit: false, sync_every_s: 1800}
# `opes:` above is shorthand for the PLUMED preset `helix_alpharmsd` (§3, blocks/plumed/presets). The general form, `plumed: {cvs, bias, print}`,
# is used for any other CV/bias; validate refuses a job that gives both.
site_report:                   # optional hook; replaces fe_report.py
  centre: {resname: FE1}
  partners: [[HD1, NE2], [HD2, NE2], [HD3, NE2], [AN1, OD1], [IE1, O], [WT1, OW]]
```

### Machine configuration (`machines.yaml`) and automatic detection

One file describes **all** the user's machines. It is the same file on every machine. `mdjobs` finds the entry for the
machine it runs on, so neither the code nor CLAUDE.md contains machine facts. The user maintains the values.

Lookup of the file: `--machines FILE`, then `$MDJOBS_MACHINES`, then `<repo>/machines.yaml`, then `~/.config/mdjobs/machines.yaml`.

Which machine am I on? The first rule that applies wins:
1. `--machine NAME`
2. `$MDJOBS_MACHINE`
3. the first entry whose `detect` rules match. A rule matches if a hostname regex matches `socket.getfqdn()` or
   `socket.gethostname()`, AND every `env_present` variable is set, AND every `path_exists` path exists.
4. Otherwise error: print the hostname seen and the configured machines.

Login and compute nodes usually have different hostnames, so `detect.hostname` takes a list of patterns. Inside a job the
runner never re-detects: it reads the machine name stored in `job.resolved.yaml` at build time.

`mdjobs machine` prints the detected machine, the rule that matched, the resolved paths, the engines found and their
capabilities. `mdjobs machine --check` also verifies that the configured paths and venv exist, without calling any engine (rule 4).

```yaml
# machines.yaml (example layout; values in <> are filled in by the user)
mirfakts:
  detect: {hostname: ["^mirfak"]}
  scheduler: slurm
  accounting: false                      # sacct disabled -> status = squeue + state.json
  slurm: {partition: gpu, gres: "gpu:1", cpus_per_task: 8, time: null, extra: []}
  paths:
    home: <home dir>
    data: null                           # no data area on this machine: results_to: data is refused here
    scratch: null                        # null = run in place (no staging)
  python:                                # how submit.sbatch activates mdjobs on the compute node
    modules: []                          # e.g. [python/3.11] on machines with a Python module
    venv: <path to venv>                 # created from that Python; `pip install -e <repo>`
    # conda: {base: <conda base>, env: mdjobs}   # alternative to venv
  engines:                               # an engine listed here = capability of this machine
    amber:
      modules: []                        # module name(s) to load, OR:
      amber_home: /Soft/AMBER/pmemd26    # from earlier notes: holds bin/pmemd and bin/pmemd.cuda
      # pmemd_cpu / pmemd_gpu: optional explicit commands; default $AMBERHOME/bin/pmemd and pmemd.cuda (never pmemd.MPI automatically)
    gromacs:
      modules: [cuda/12.8, GROMACS/2026.4-plumed2.10.1]
      gmx: /Soft/GROMACS/gromacs-2026.4-plumed/bin/gmx_mpi      # optional: default = gmx_mpi or gmx on PATH after the module load
      plumed: true
      env: {PLUMED_KERNEL: /Soft/PLUMED/plumed-2.10.2/src/lib/libplumedKernel.so}
    cpptraj: {path: /Soft/conda_mcanyelles/envs/AmberTools/bin/cpptraj}
  maxh: 8000
  analysis: {nice: 19, omp_threads: 1, detach: true}           # user rule on this machine
csuc:
  detect: {hostname: ["<login pattern>", "<compute pattern>"]}
  scheduler: slurm
  accounting: true
  slurm: {partition: <gpu partition>, gres: "gpu:1", cpus_per_task: 8, time: "24:00:00", extra: ["--signal=B:USR1@900"]}
  paths: {home: <home>, data: $DATA, scratch: $SCRATCH}          # env vars are expanded inside the job
  python: {modules: [<python module>], venv: <venv path>}
  engines:
    gromacs:
      modules: [gcc/13.3.0, cuda/12.4.1, openmpi/5.0.3, gromacs/2026.1]
      ld_library_path_prepend: [/prod/gcc-13.3.0/gcc/lib64, /prod/cuda-12.4.1/cuda/targets/x86_64-linux/lib]
      plumed: true
      login_node_runs_engine: false
    amber: {modules: [<amber module>]}
  staging: {results_to: data}
  maxh: 23.3
picard:
  detect: {hostname: ["<pattern>"]}
  # same keys; any engine not listed is simply not available on this machine
```

Rules for the code:
- Every key is optional except `detect`, `scheduler` and `paths.home`. The schema has a field for each item above, and a
  new machine is a new entry with no code change.
- Capabilities are derived from `engines:` (`amber`, `gromacs`, `gromacs_plumed` when `plumed: true`). `validate` refuses a
  job whose method needs an engine the machine lacks, or a `results_to` the machine cannot provide.
- **Path placeholders** in job YAMLs: `{home}`, `{data}`, `{scratch}` and `{replica}` are resolved from the machine
  entry, so the same job YAML works on any machine (for example `workdir: "{home}/md/alox5/gamd/rep{replica}"`).
- `machine:` in a job YAML is optional. If it is given and differs from the detected machine, `validate` and `build`
  warn and `submit` refuses (jobs are submitted from the machine that runs them).
- Module loads happen in `submit.sbatch` in the listed order: `python.modules`, then the modules of the engine the
  method uses. Then `ld_library_path_prepend` (only directories that exist), then `env`.


## 6. Job directory contract

```
<workdir>/
  job.yaml               # the user's file, verbatim
  job.resolved.yaml      # defaults + machine entry merged (incl. the detected machine name), absolute paths, package version + git hash
  identity.json          # identity fields + sha256 of topology/coordinate inputs (see below)
  inputs/                # rendered at build: Amber NN_*.in or GROMACS *.mdp (+ sha256 manifest)
  submit.sbatch          # generated by Jinja2, commented, editable
  state.json             # written only by the runner and submit: stages, progress, gate verdict, exit codes, SLURM ids
  commands.log           # every external command: argv, cwd, start, end, rc
  logs/                  # SLURM stdout/stderr (%x_%j.log)
  <legacy output names>  # 01_Min.out … 07_Prod_001.out … 09_GaMD_Equil.gamd.log … prod.cpt, COLVAR, State.data …
```

- **Output names are the legacy names**, so the user's analysis habits and existing runs keep working.
- **Identity** means the fields whose change invalidates a running directory. A rerun with different identity exits
  with code 2 unless `--allow-config-change` is given.
  - Amber: legacy `run_config.txt` set (system type, prmtop, inpcrd, protein/het residues, nsolute, temp, cut,
    barostat, traj_ps, seg_ns, prod prefix) + sha256 of prmtop/inpcrd.
  - OPES: CV residues and dimension, barrier, temperature, monitor ranges/windows (they change the COLVAR columns).
    `seed` only matters before `prod.tpr` exists.
  - Extending lengths (`prod_ns`, `gamd.prod_ns`, `long.ns`), gate and sanity settings and SLURM resources are not identity.
- Resume is file-based exactly as in the legacy code: Amber `NAME.done`; GROMACS `<stage>.gro`, `prod.cpt` +
  `State.data` + `plumed_variant.txt`, `.prod_done`. `state.json` is a report. It never overrides the files.
- `mdjobs run --smoke` works in `<workdir>/dryrun/` with the legacy DRY_RUN reductions and never touches the real run.

## 7. Runner, SLURM and staging (summary; details in docs/LEGACY_SPEC.md)

- `submit.sbatch` = SBATCH header from the machine entry + job, module loads, env, `ld_library_path_prepend`, `GMX_MAXBACKUP=-1`,
  `PLUMED_NUM_THREADS`, a submission record (date, host, job id, resolved command), then `exec mdjobs run <workdir>`.
- Chaining: `--chain N` submits N jobs with `afterany`, as legacy `submit_chain.sh` did. The runner is idempotent.
- Staging (machines with `paths.scratch` set) is implemented in `core/slurm/staging.py` for **all methods**, driven by each plugin's `outputs()`:
  1. Space test on the results dir: actually write `need_mb` MB, because quotas are not visible to `statvfs`.
  2. Copy inputs in. Restore earlier results (newer file wins; inputs are never overwritten).
  3. Run in `$SCRATCH`, with a whitelisted sync every `sync_every_s`, and sync + archive on SIGUSR1 (`--signal=B:USR1@900`).
  4. Final sync, then a full archive to `<results>/<jobid>/`.
  Results dir: `results_to` = `data` (`$DATA/<path relative to home_root>`), `home` (the submit dir) or an absolute path.
  The `<jobid>/` archive is never read on resubmission. Resubmission must use the same `results_to`, otherwise the
  run starts over. The whitelist for OPES is the legacy one. The Amber whitelist is new (no legacy equivalent, so
  record it in DEVIATIONS) and must include `state.json`.

## 8. Analysis and conversion (ported, then generalized)

| subcommand | legacy | generalization required |
|---|---|---|
| `analyse gamd reweight-prep/pmf` | `gamd_pipeline/analysis/gamd_reweight.py` | none (keep the maths and output formats byte-identical) |
| `analyse opes colvar` | `helpers/analyse_colvar.py` | implement `--cv2` (its usage line documents it but argparse lacks it) → 2D half-vs-half FES |
| `analyse opes blocks` | `helpers/blk.sh` | read column positions from the `#! FIELDS` line instead of assuming the 1D layout; thresholds as options |
| `analyse opes frames` | `helpers/extract_cv_frames.sh` | gmx from `machines.yaml`; same selection rules (stride, min separation, last 2 strides excluded) |
| `analyse cpptraj PRESET` | `md_pipeline/analysis/*.trajin` | generate masks from the job (protein range, NSOLUTE, site pairs) instead of hard-coded `:1-673`, `:678-34873` |
| `convert amber2gmx` / `check-topology` | `helpers/amber2gmx.py`, `check_topology.py` | metal/site residue names and restraint groups from options; keep the CMAP-type split and the posres force-constant conversion |

On machines with `analysis.nice`, `analyse` runs under `nice -n 19` with `OMP_NUM_THREADS=1`. `--detach` uses
`setsid nohup` and writes a progress file. Never submit analyses to SLURM on mirfakts: the GPU jobs use all 16 cores.

## 9. Testing (pytest; never real engines)

1. **Golden capture from legacy (first task).** Run the stdlib legacy helpers on synthetic fixtures and store their
   outputs in `tests/golden/`:
   - `render_inputs.py` (env vars) for both system types
   - `gamd_inputs.py` (nvt and npt)
   - `check_equil.py` on synthetic `.out` files (PASS, FAIL and not-evaluable cases)
   - `make_plumed.py` (1D, 2D, monitors, windows, `--monitor`, `--restart`)
   - `topo_info.py`
   - `gamd_reweight.py` on synthetic logs
2. **Driver parity.** Run legacy `gamd_pipeline/run_MD.sh` and legacy `opes_pipeline/run_opes_gmx.sh` in a temp dir
   with the mock engines, then run `mdjobs run` on the same job. Compare the set of generated `*.mdin` / `*.mdp` /
   `plumed.dat` files byte-for-byte, and compare the engine argv sequence. Seeds, `nstlim`, `-ref` and `-x` must match.
3. **Scenario tests:** port the 12 scenarios A–L of `gamd_pipeline/tests/run_tests.sh` (full flow both systems, gate
   fail → exit 3, gate extension, rerun skips everything, config change refused, smoke runs, missing/bad ranges, engine
   failure, box blow-up caught, NVT/NPT GaMD inputs, watchdog). Add OPES scenarios: full flow, from_state, variant probe
   fallback (HA1 rejected → HA2), wall-time stop → exit 4 and resume with `RESTART`/`STATE_RFILE`, grompp extra warning refused,
   staging restore and whitelist.
4. Schema tests: every example YAML validates; typos and impossible ranges fail with a clear message.
5. CI-style command: `pytest -q` must pass before any commit. The user can run an optional `pytest -m realtop` with
   real topologies (`MDJOBS_REAL_TOP_DIR`).

## 10. Milestones (one at a time; stop for user review after each)

- **M0** Core: registry, plugin contract, stage types (EngineStage, SegmentedStage, CheckpointedStage, GenerateStage,
  CheckStage, ProbeStage; MultiWalker/Array/Driver as interfaces only), generic runner, state, identity, machines.yaml + detection, `validate`,
  mock engines, `methods/_template` (a toy method on the mock engine), conformance suite green for `_template`,
  `mdjobs dev new-method`. Golden capture from legacy (§9.1).
- **M1** Amber blocks (topology, namelist, render, equilibration chain, segments, sanity, gate, boost) at parity with golden.
- **M2** Methods `cmd` and `gamd` as plugins + scenarios A–L + driver parity + conformance.
- **M3** GROMACS blocks + PLUMED builders (helix preset byte-identical) + method `opes` (full, from_state) + conformance.
- **M4** sbatch rendering, submit/chain/array, status, staging (+ fake `sbatch`/`squeue`/`sacct` on PATH).
- **M5** Analysis subcommands. **M6** `convert`. **M7** 08_Long templates and the `cmd` long stage.
- After M7, new methods are added one at a time with `/mdjobs-new-method`.

## 11. Conventions

- Python ≥ 3.10, full type hints, pydantic v2 (`model_config = ConfigDict(extra="forbid")`), typer, ruff (line 120), pytest.
- No `shell=True`. Command strings from `machines.yaml` (e.g. an explicit `pmemd_cpu`) are `shlex.split` after formatting.
- Log lines keep the legacy tags `[run ]`, `[skip]`, `[gate]`, `[box ]`, `[watch]`, `[info]`, `[warn]`, `[dry ]` on
  stdout (they go to the SLURM log). Error messages say what failed, where to look and which option overrides it, as the legacy messages do.
- Write files atomically where a crash could leave them half-written (`state.json`, manifests).
- Every intentional behavior change goes into `docs/DEVIATIONS.md` (what, why, legacy behavior, test that covers it).
- Small commits with an imperative subject. Do not commit run outputs or large binaries.

## 12. Decisions taken with the user, and remaining open items

Decided:
- **Barostat: Berendsen for every protocol and system type** (07, 08, GaMD NPT). The user wants one barostat
  everywhere, the least faulty one. Reasons: the Lipid21 author prefers Berendsen for membranes (MC lowers the area per
  lipid by about 3 Å²); there are reports of membrane defects with MC + semi-isotropic coupling in Amber; MC with GaMD is
  unverified. For solution systems the cost (unphysical volume fluctuations) does not affect the planned analyses.
  `mc` stays selectable for cmd, with a `[warn]`. It is refused for gamd (legacy behavior).
- **Gate on by default for cmd** (after 07, before 08_Long), as for gamd. It can be disabled per YAML.
- **Membrane 08_Long.in** is created from membrane `07_Prod.in` with `dt=0.004`, `gamma_ln=2.0`, `ntpr=2500`,
  `ntwr=250000` and `ntwx` from `traj_ps` (25000 at 100 ps), keeping the semi-isotropic `csurften` coupling and the
  `@BAROSTAT@` token. It is unvalidated until a smoke run on a real engine. Mark it so in the template header.
- **OPES heating keeps `gen-seed = -1`** (random, legacy). The production `ld-seed` default stays `replica*100000+1`.
- **Name: `mdjobs`.** Python env: a **venv** per machine, created from that machine's Python (a module where available); conda optional. Defined in `machines.yaml`.
- **Machines** (currently mirfakts, csuc, picard) are configured only in `machines.yaml` and detected automatically (§5). Machine facts never go into code or CLAUDE.md.
- **Engines are modules** (or `amber_home`). The CPU Amber engine is plain `pmemd`; `pmemd.MPI` is never selected automatically (it fails on most of the user's machines).

Still open (ask the user; do not guess):
1. Real-engine smoke runs for the new membrane 08_Long and for GaMD with semi-isotropic coupling (`csurften`).
The user fills in `machines.yaml`. If a value the code needs is missing, `validate` or `mdjobs machine --check` must say which key, for which machine.

