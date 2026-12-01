# machines.yaml

One file describes all your machines. `mdjobs` picks the entry of the machine it runs on. A starting point is
[examples/machines.example.yaml](../examples/machines.example.yaml) (its `testbox` entry is for the test suite).

## Which file, which machine

The file:

1. `--machines FILE`, else
2. `$MDJOBS_MACHINES`, else
3. `<repository>/machines.yaml`, else `~/.config/mdjobs/machines.yaml`.

If 1 or 2 is given and the file does not exist, there is no fallback.

The machine:

1. `--machine NAME`, else
2. `$MDJOBS_MACHINE`, else
3. the first entry whose `detect` block matches: one of the `hostname` regular expressions matches the full or short host name,
   **and** every `env_present` variable is set, **and** every `path_exists` path exists. An empty `detect` block never matches.

Inside a job the machine is not detected again: `run` uses the entry stored in `job.resolved.yaml` at build time. After changing
`machines.yaml`, build again.

## Keys

Only `detect`, `scheduler` and `paths.home` are required. Unknown keys are errors.

```yaml
mycluster:
  detect: {hostname: ["^login", "^gpu\\d+"], env_present: [], path_exists: []}
  scheduler: slurm                 # the only value
  accounting: true                 # false: `status` does not call sacct
  slurm: {partition: gpu, gres: "gpu:1", cpus_per_task: 8, time: "24:00:00", extra: []}
  paths:
    home: /home/me
    data: $DATA                    # optional
    scratch: $SCRATCH              # optional; setting it turns on staging inside jobs
  python:
    modules: [python/3.11]
    venv: /home/me/venvs/mdjobs    # or: conda: {base: /opt/conda, env: mdjobs}
  engines:                         # an engine listed here is available on this machine
    amber:
      modules: [amber/24]          # give modules, amber_home, or both pmemd_cpu and pmemd_gpu
      amber_home: null
      pmemd_cpu: null              # full command; default $AMBERHOME/bin/pmemd
      pmemd_gpu: null              # full command; default $AMBERHOME/bin/pmemd.cuda
    gromacs:
      modules: [gromacs/2026]
      gmx: null                    # default: gmx, else gmx_mpi, from PATH
      plumed: true                 # needed by the `opes` method
      env: {PLUMED_KERNEL: /path/libplumedKernel.so}
      ld_library_path_prepend: [/path/to/lib]    # only folders that exist are added
    cpptraj: {path: /path/to/cpptraj}
  staging: {results_to: data}      # optional default for jobs
  maxh: 23.3                       # wall-time budget in hours for checkpointed GROMACS runs
  analysis: {nice: 19, omp_threads: 1, detach: true}
```

Notes:

- Paths may use environment variables and `~`. Variables that only exist inside a job (`$SCRATCH`) are expanded there. A job
  YAML that uses `{data}` or `{scratch}` needs the variable at the time you run `validate` or `build`.
- `capabilities`, shown by `mdjobs machine`, come from `engines`: `amber`, `gromacs`, `gromacs_plumed` (when `plumed: true`),
  `cpptraj`, `mock`. `validate` refuses a method whose engine is missing.
- `python.venv` wins over `python.conda`. After activation, `mdjobs` must be on `PATH`.
- Amber jobs need both the CPU and the GPU `pmemd`: the run checks both before the first stage. `pmemd.MPI` is never chosen by
  itself.
- GROMACS: the engine gets `-ntmpi 1` unless the binary name contains `mpi`; `-ntomp` is `$SLURM_CPUS_PER_TASK`, else
  `$OMP_NUM_THREADS`, else 8.
- If `gmx --version` fails because the system C++ library is too old, the run searches for a newer `libstdc++.so.6` under the
  folders in `$LIBSEARCH` (default `/prod /opt /apps /usr/local /software`) and logs the folder it used.
- `cpptraj` is used for the `coords/*.pdb` snapshots of Amber stages and for `mdjobs analyse cpptraj`. Without an entry it is
  looked up on `PATH`, then in `$AMBERHOME/bin`.
- `analysis`: `nice` and `omp_threads` apply to `mdjobs analyse`; `detach: true` runs analyses in the background.

## Check

```bash
mdjobs machine            # what was detected, and why
mdjobs machine --check    # do the configured paths exist? (no engine is called; modules are not checked)
```
