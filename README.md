# mdjobs

One YAML file describes one job (one system, one method, one replica). `mdjobs` validates it, builds a job directory, submits
it to SLURM, runs it on the compute node, reports its status and analyses the results. Methods: `cmd` and `gamd` (Amber),
`opes` (GROMACS + PLUMED). They replace the scripts in `gamd_pipeline/`, `md_pipeline/` and `opes_pipeline/`.

**Status:** ported and tested against mock engines only. Nothing has run on a real MD engine yet: start with
`mdjobs submit JOB.yaml --smoke` on each machine, and read `docs/DEVIATIONS.md` (every change from the legacy scripts).

## Install (once per machine)

```bash
python3 -m venv ~/venvs/mdjobs && source ~/venvs/mdjobs/bin/activate
pip install -e /path/to/mdjobs            # add [analysis] for numpy/matplotlib, [convert] for parmed/scipy
cp examples/machines.example.yaml machines.yaml   # describe your machines (paths, modules, venv, engines)
mdjobs machine --check
```

## Use

```bash
mdjobs methods                      # methods and example job files (src/mdjobs/methods/<name>/examples/)
mdjobs validate JOB.yaml            # schema, files, residue ranges; never starts an engine
mdjobs build JOB.yaml               # job directory: inputs/ (editable), submit.sbatch, identity.json
mdjobs submit JOB.yaml --smoke      # tiny version of every stage in <workdir>/dryrun
mdjobs submit JOB.yaml --chain 4    # four jobs, each continuing the previous one
mdjobs status ~/md                  # stage, progress, last exit code, SLURM state of every job below
mdjobs clone JOB.yaml --replica 2-3
mdjobs analyse gamd reweight-prep --logs rep1/10_GaMD_Prod_*.gamd.log --temp 310 --out w.dat
mdjobs analyse opes colvar COLVAR --barrier 100
mdjobs analyse cpptraj image <jobdir>
mdjobs convert amber2gmx --prmtop sys_hmr.parm7 --rst7 sys.rst7 --prefix sys
```

Exit codes of `mdjobs run`: 0 finished, 1 error, 2 configuration refused, 3 stabilization gate stop, 4 wall-time stop
(resubmit to continue).

Rules: `build` never overwrites a run of another identity (use `--force`, which moves the old run to `.replaced/`), inputs you
edit by hand in `inputs/` are used as they are (with a warning), and old runs and results are moved aside rather than deleted.

## Documentation

Using the package:

- [User guide](docs/user_guide.md) — job files, commands, job directory, resuming, SLURM and staging, known limits
- [machines.yaml](docs/machines.md) — describing your machines
- [Methods](docs/methods.md) — what `cmd`, `gamd` and `opes` run, check and accept
- [Analysis and conversion](docs/analysis.md)
- [YAML reference](docs/yaml_reference.md) — every key and default (generated)

Changing it:

- [Architecture](docs/architecture.md) and [Adding a method](docs/ADDING_A_METHOD.md)
- `CLAUDE.md` — design and rules
- `docs/LEGACY_SPEC.md`, `docs/DEVIATIONS.md` — behaviour of the legacy pipelines and every difference
- `docs/PROGRESS.md` — development log

## Tests

```bash
pip install -e '.[dev]' && pytest -q        # never runs real engines
```
