# User guide

`mdjobs` runs one molecular dynamics job described by one YAML file: one system, one method, one replica. It checks the file,
writes a job directory, submits it to SLURM, runs the stages on the compute node, reports progress and analyses results.

This guide describes what the code does (version 0.1.0). **Everything has been tested against mock engines only.** No stage has
run on a real Amber, GROMACS or PLUMED installation, no job has gone through a real SLURM queue, and the ParmEd conversion has
only been tested with stand-ins. Run `--smoke` first on every machine.

Related pages: [machines.yaml](machines.md), [methods](methods.md), [analysis and conversion](analysis.md),
[architecture](architecture.md), [every YAML key](yaml_reference.md).

## 1. Install

```bash
python3 -m venv ~/venvs/mdjobs && source ~/venvs/mdjobs/bin/activate
pip install -e /path/to/mdjobs
```

Python 3.10 or newer. Required packages: pydantic, PyYAML, typer, Jinja2. Optional extras: `[analysis]` (numpy, matplotlib),
`[convert]` (parmed, numpy, scipy), `[dev]` (pytest, ruff, numpy).

Install with `-e` (editable): `mdjobs` looks for `machines.yaml` at the repository root, relative to its own source files.

Then describe your machines and check the paths:

```bash
cp examples/machines.example.yaml machines.yaml    # then edit it, see machines.md
mdjobs machine --check
```

## 2. A job file

```yaml
schema: 1                      # required
name: alox5_gamd_rep1          # letters, digits, _ - .  (becomes the SLURM job name)
method: gamd                   # cmd | gamd | opes   (`protocol:` is accepted instead)
replica: 1                     # default 1; changes the random seeds
workdir: "{home}/md/alox5/gamd/rep{replica}"
system:
  type: solution
  prmtop: ../build/sys.parm7
  inpcrd: ../build/sys.rst7
  protein_residues: 1-673
  het_residues: 674-677        # or "none"
slurm: {time: "7-00:00:00"}    # optional overrides of the machine entry
```

- Unknown keys are errors.
- Relative paths are resolved against the folder of the YAML file; `~` is expanded.
- `{home}`, `{data}`, `{scratch}` and `{replica}` are replaced in every string. A placeholder whose value the machine does not
  provide is an error.
- `workdir` may not contain spaces or shell characters (the batch script cannot take them).
- `machine:` is optional. If it names another machine than the one detected, `validate` warns and `submit` refuses.

Complete examples are in `src/mdjobs/methods/<method>/examples/` (`mdjobs methods` lists them). They use tiny placeholder
structures: copy the YAML and point it at your own files.

Keys common to every method:

| block | keys |
|---|---|
| top level | `schema`, `name`, `method`, `machine`, `replica`, `workdir` |
| `slurm` | `time`, `cpus_per_task`, `gpus` (0 = no GPU request), `partition`, `extra` (list of extra `#SBATCH` options) |
| `staging` | `results_to`, `archive_to`, `need_mb`, `auto_resubmit`, `sync_every_s` (section 7) |

## 3. Workflow

```bash
mdjobs validate job.yaml            # checks only
mdjobs build job.yaml               # writes the job directory
mdjobs submit job.yaml --smoke      # tiny version of every stage, in <workdir>/dryrun
mdjobs submit job.yaml              # the real run
mdjobs submit job.yaml --chain 4    # four jobs, each starting when the previous one ends
mdjobs submit job.yaml --rep 3      # replica 3 of the same job: writes job_rep3.yaml and submits it
mdjobs status ~/md                  # all job directories below ~/md
mdjobs clone job.yaml --replica 2-3 # writes job_rep2.yaml, job_rep3.yaml
```

`validate`, `build`, `submit` and `status` never start an MD engine, so they are safe on a login node. The code refuses to
start any engine outside `mdjobs run` and `mdjobs analyse`.

## 4. Commands

`--machine NAME` and `--machines FILE` select the machine entry and the `machines.yaml` file on `validate`, `build`,
`submit`, `status` and `machine`.

| command | what it does |
|---|---|
| `validate JOB.yaml` | schema, files, residue ranges, engine availability on the machine, stage list. Exit 2 on any error. |
| `build JOB.yaml [--force] [--clear-stale]` | validates, then writes the job directory. |
| `submit JOB.yaml\|DIR [-r N] [--chain N] [--smoke] [--print]` | `sbatch`. With a YAML file it validates and builds first, **also with `--print`**. With a directory it submits what is there. Refuses while jobs of that directory are queued or running. `-r N` / `--rep N` submits another replica of a YAML file (below). |
| `status [DIR\|JOB.yaml ...] [--json]` | job, method, machine, state, stage, progress (ns), last exit code, SLURM state, age. Without arguments it searches the current folder (four levels deep). |
| `run DIR [--smoke] [--allow-config-change]` | the job side: runs the stages. `submit.sbatch` calls it; you can also call it by hand. |
| `clone JOB.yaml --replica 2\|2-4\|2,5` | copies of the YAML with another `replica:` and a `_repN` name suffix. Needs `{replica}` in `workdir`. Never overwrites. |
| `machine [--check]` | detected machine, the rule that matched, paths, engines. `--check` tests that configured paths exist. |
| `methods [--all]` | registered methods, versions, engines, example files. |
| `analyse ...`, `convert ...` | see [analysis and conversion](analysis.md). |
| `dev new-method`, `dev yaml-reference` | see [architecture](architecture.md). |

### Another replica: `submit --rep N`

`mdjobs submit job.yaml --rep 3` (or `-r 3`) writes `job_rep3.yaml` next to `job.yaml`, exactly as
`mdjobs clone job.yaml --replica 3` does (`replica:` changed, `_rep3` name suffix, comments kept), and submits that file. The
job directory, its `job.yaml` and `job.resolved.yaml`, and the seeds are therefore those of replica 3. It works with
`--chain`, `--smoke` and `--print` (`--print` submits nothing, but writes the file and builds, as `submit` with a YAML always
does).

- If `job.yaml` already is replica N, it is submitted itself and no file is written.
- `workdir` must contain `{replica}`, so that two replicas never share a directory.
- An existing `job_rep3.yaml` is used if it is exactly the copy that would be written (so the smoke run and the real run can
  both use `--rep 3`). If it differs (you edited it, or `job.yaml` since), nothing is overwritten and the command stops: submit
  `job_rep3.yaml` itself, or move it away to make it again.
- A job file that fails validation, or names another machine, leaves no `job_rep3.yaml` behind.
- Only job files you keep outside the job directories: a built job directory, or the `job.yaml` inside one, is refused for
  another replica.
- Only `replica:` and the name change. Other values follow the replica only where you wrote `{replica}`; in an `opes` job, a
  number in `prod.seed` would give every replica the same production seed, so leave it at `auto`.

## 5. The job directory

```
<workdir>/
  job.yaml               your file, copied
  job.resolved.yaml      every default filled in, the machine entry, the mdjobs version and git hash
  identity.json          what must not change between submissions (section 6)
  inputs/                rendered engine inputs and MANIFEST.sha256
  submit.sbatch          the batch script
  logs/                  SLURM output (<job name>_<job id>.log)
  state.json             written by submit and run: status, stages, verdicts, SLURM ids
  commands.log           every engine command with its folder, times and exit code
  <engine output files>  see methods.md
  dryrun/                the smoke run
  .replaced/             files and old runs that were moved out of the way
```

### Editing generated files

You may edit files in `inputs/` and `submit.sbatch`.

- `run` uses them as they are and prints `[warn] hand-edited: ...`.
- A later `build` keeps your edit. `build --force` replaces it and saves a copy in `.replaced/`.
- Some values are set by the runner and override the input file: the seed (`ig=-1`) and `nstlim` of the Amber production
  segments (07, 08, GaMD production). Change lengths in the YAML, not in these files.
- For `opes`, the copies of `.top`, `.gro` and `.ndx` in `inputs/` are part of the identity: editing them makes `run` refuse.
- Editing `job.yaml` inside the job directory has no effect until you build again.

## 6. Resuming, extending, changing

Whether a stage is done is decided by the files on disk (`NAME.done` for Amber, a complete `<stage>.gro` or `.prod_done` for
GROMACS). `state.json` is a report. Submitting again continues where the last job stopped.

**Identity.** `build` and `run` refuse a directory whose identity changed (exit 2). For Amber jobs: system type, the paths and
checksums of `prmtop` and `inpcrd`, residue ranges, `nsolute`, temperature, cut-off, barostat, `traj_ps`, `seg_ns`, the density
chunking. For `opes`: the checksums of the structure and start files, protein atom count, temperature, start mode, and the CV
and bias definition. Details per method are in [methods](methods.md).

**Extending.** Raise `md.prod_ns`, `long.ns`, `gamd.prod_ns` or `prod.ns` and submit again. A finished Amber segment that was
shorter than a full one (the last one of a total that is not a multiple of the segment length) counts as done and is not
completed, so the simulated total stays short by that amount; `run` warns. Choose totals that are multiples of the segment
length.

**Changing the identity on purpose.**

- `build --force` moves the whole old run to `.replaced/run-N/` and builds a new one. Input files of the job must not live inside
  the job directory.
- `run --allow-config-change` continues the existing files with the new settings and rewrites `identity.json`.

**Stale records.** If a job was killed and `state.json` still says queued or running, `build` asks `squeue`. If `squeue` no
longer lists the job, it continues with a warning. If `squeue` cannot be asked, check yourself and use `--clear-stale`.

**Smoke runs** (`--smoke`) work in `<workdir>/dryrun` with a copy of the current inputs and very short stages. Each smoke run
starts fresh; the previous one is moved to `.replaced/dryrun-N`. They never change the real run and are never staged. The Amber
gate is skipped. `status` reports the real run, not the smoke run.

## 7. SLURM and staging

### The batch script

`build` writes `submit.sbatch`: `#SBATCH` lines (job name, one node, one task, CPUs, GPU request, partition, time, working
folder, log file, plus `extra` from the machine and then the job), `module load` lines (Python modules first, then the engine's),
library folders, engine environment variables, activation of the Python environment, and `exec mdjobs run <workdir>`.

`submit --chain N` submits N jobs with `--dependency=afterany`. The runner is idempotent: once everything is done, later jobs of
the chain exit at once.

### Exit codes of `mdjobs run`

| code | state | meaning |
|---|---|---|
| 0 | finished | all stages done |
| 1 | failed | engine failure, failed sanity check, missing file |
| 2 | failed | configuration refused (identity changed, invalid job, results that must not be continued) |
| 3 | stopped | the Amber stabilization gate failed or could not be evaluated. The verdict is stored: further jobs stop at once until the data or the gate settings change |
| 4 | walltime | wall-time budget reached and checkpoint written (`opes` unbiased and production stages). Submit again. Inside `submit.sbatch` this is reported to SLURM as success |

A job stopped by SIGTERM or SIGINT forwards the signal to the engine. State `interrupted`: exit 4 in a checkpointed stage,
otherwise 1.

### Staging through scratch

Staging happens when the machine has `paths.scratch`, the run is inside a SLURM job, and it is not a smoke run.

1. Write `need_mb` MB (default 1000) into the results folder to test the quota.
2. Copy the inputs to scratch (for Amber also `prmtop`, `inpcrd` and `long.prmtop_hmr`, into `staged_inputs/`) and restore
   earlier results (the newer file wins).
3. Run in `$SCRATCH` (if that folder is already named after the job id) or in `$SCRATCH/mdjobs-<name>-<jobid>`.
4. Copy results back every `sync_every_s` seconds (default 1800), on SIGUSR1 (the script asks SLURM for it 900 s before the end),
   and at the end.
5. Make a full copy in the archive folder.

Which files count as results is defined by each method. Nothing in the results folder is deleted: a file the run removed is moved
to `.replaced/staging-<jobid>/`.

| key | values | default |
|---|---|---|
| `staging.results_to` | `home` (the job directory), `data`, or an absolute path | the machine's `staging.results_to`; else `data` if the machine has `paths.data`; else `home` |
| `staging.archive_to` | `same` (`<results>/<jobid>/`), `none`, `home`, `data`, a path | `same` |
| `staging.auto_resubmit` | `true` submits the next job after exit 4, unless one is already queued | off |

With `results_to: data` the folder is:

- the job directory itself, if it is already inside the data area;
- `$DATA/<path relative to home>`, if the job directory is under `paths.home`;
- `$DATA/_outside_home/<whole path>`, otherwise.

Safety rules:

- A separate results folder records which job writes it (`.mdjobs-owner.json`). Results of another job directory or identity,
  or result files nobody recorded, are not continued.
- If earlier results of this job are in another folder than the one it would use now, the run refuses, whether it is staged or run
  by hand. `--allow-config-change` overrides, and also accepts a changed identity.
- If the final copy fails, the job exits 1, is not resubmitted, and later jobs refuse to run until you rescue the files from the
  scratch folder and delete `<workdir>/.mdjobs-copy-failed`.

## 8. Log tags

`[run ]` a stage or engine call starts, `[skip]` already done, `[gate]` gate verdict, `[box ]` automatic restart after a box
change, `[watch]` the watchdog, `[info]`, `[warn]`, `[dry ]` smoke run. Errors go to stderr.

## 9. Known limits

- Never run on real engines or a real queue (see the top of this page). In particular `mdjobs` decides that GROMACS has PLUMED
  from the text of `gmx --version`; check this in the first smoke run.
- `md.barostat: mc` changes only the production inputs (07 and 08); equilibration inputs keep Berendsen.
- The automatic restart after "Periodic box dimensions have changed too much" applies to the Amber equilibration stages (01–06)
  only. In 07, 08 and GaMD the job fails, and raising `md.max_box_restarts` does not help there; use `md.cpu_stages`.
- `machine --check` reports an `engines.gromacs.gmx` entry that is a command with arguments as missing, although `run` accepts it.
- `engines.gromacs.login_node_runs_engine` is accepted in `machines.yaml` and not used.
- After a metadynamics job that was killed, `HILLS` may be ahead of or behind the checkpoint. `run` warns; it does not repair.
- The work of a PLUMED moving restraint may start again from zero after each resume (not checked on real PLUMED).
- SLURM job arrays, multiple walkers and driver-type workflows are not implemented (only proposed, see
  [DESIGN_array_stage](DESIGN_array_stage.md)).
