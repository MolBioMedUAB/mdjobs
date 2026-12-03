---
name: mdjobs-new-job
description: Create the job YAML for one mdjobs molecular dynamics run (method cmd, gamd or opes, solution or membrane system) and package it with its input files as a tar.gz ready to copy to the cluster. Use this whenever the user wants to set up, prepare, package or send an MD job, a simulation, an Amber or GROMACS run, a GaMD or OPES run, a replica, or asks for a tar of the input files for a machine, even if they do not say "mdjobs" or "YAML". It asks every question needed (method, machine, input files, system, simulation length, SLURM time, replica), checks the result locally with `mdjobs validate` (no engine is run), and writes the commands the user runs on the machine.
disable-model-invocation: true
---

# /mdjobs-new-job $ARGUMENTS

You create **one job**: one YAML file, its input files, and a `tar.gz` that the user copies to a machine, unpacks, checks and
runs. Work through the phases in order. Ask the questions in Phase 1 before writing anything. Do not guess physics,
paths, machine names or lengths.

## Rules
- The machine has mdjobs installed in its venv. The archive does **not** contain mdjobs source code.
- Never run `mdjobs run`, `gmx`, `pmemd` or `cpptraj`. `validate` and `build` are the only mdjobs commands you run, and only
  when the local `machines.yaml` has the target machine (see Phase 4).
- Never ssh to a machine, never submit a job, never edit `machines.yaml`, never touch `gamd_pipeline/`, `md_pipeline/` or
  `opes_pipeline/`.
- The archive contains no local absolute paths. Use `{home}` in `workdir`, and relative paths in the YAML.
- Never put the user's name, e-mail or personal paths into the YAML, the README or any message you send elsewhere.
- Unconfirmed defaults are labelled as such when you propose them. Copy defaults from the method's example, not from memory.

## Phase 0: Read (no questions yet)
1. Run `mdjobs methods` to see the registered methods (`cmd`, `gamd`, `opes`) and their example files.
2. Read `docs/yaml_reference.md` (every key) and the example YAML of the chosen method in
   `src/mdjobs/methods/<method>/examples/`. Those examples are the template: keep their key order and comments.
3. Read `docs/user_guide.md` §2 (job file rules: relative paths, `{home}`, `{replica}`) and `docs/machines.md`.
4. If a `machines.yaml` exists (repo root, `$MDJOBS_MACHINES`, or `~/.config/mdjobs/machines.yaml`), read it to list the
   machine names and the `engines` each one has. The machine names and paths come from that file, never from this skill.

## Phase 1: Interview (ask the missing items, a few at a time)
Ask only what is not already known from the user's message:

1. **Method**: `cmd` (Amber, classic MD), `gamd` (Amber, GaMD boost) or `opes` (GROMACS + PLUMED, OPES).
2. **Machine**: which machine name (from `machines.yaml`). Check that the machine has the engine the method needs
   (`amber` for cmd/gamd, `gromacs` with `plumed: true` for opes). Refuse the choice if it does not.
3. **Job name** (letters, digits, `_`, `-`, `.`) and **replica** (default 1).
4. **Input files, with local paths** on the user's computer:
   - cmd/gamd: the `prmtop` and `inpcrd` (`.parm7`, `.rst7`). For cmd with long production (08), also the HMR `prmtop`.
   - opes: the `.top`, `.gro` and `.ndx` (the `.ndx` must contain `System` and `Solute`). For `start.mode: from_state`, also the
     finished run folder (`<prefix>.gro`, `<prefix>.cpt`, `plumed_variant.txt`).
5. **System type**: `solution` (default) or `membrane`. For amber it picks the input templates. For opes it sets
   `system.type`, which changes the pressure coupling of the density, calpha and equil stages to semi-isotropic
   (DEVIATIONS 68; the values were approved by the user, but never run on a real membrane). Then the residue ranges:
   protein and het residues (amber), or CV residue ranges and `protein_end_resname` (opes). Ask for the residue ranges,
   never assume them.
6. **Simulation time and method settings**: production length in ns (`md.prod_ns` / `prod.ns` / `gamd.prod_ns`), the segment
   length, and, for opes, the CV, barrier and pace. For gamd, the mode and sigma0 values. Use the method's example values as
   **agent proposals, unconfirmed** if the user has no preference, and say so.
7. **Gate** (amber, on by default): keep it on unless the user says otherwise.
8. **SLURM time** and, if needed, cpus and gpus (`slurm:` block). Default to the machine entry: leave the block out.
9. **Workdir**: default `"{home}/md/<system>/<method>/rep{replica}"`. It must contain `{replica}`, so that another replica
   (`submit --rep N`, or changing `replica:`) gets a new folder.

Stop asking once you can fill every required key of the example.

## Phase 2: Summary, then confirm
Show the user, in a short list: method, machine, job name, replica, every input file (local path and size), the length, the
SLURM time, the workdir, and any value you proposed. Wait for a clear yes before writing the package.

If nobody can answer (a non-interactive or delegated run), you cannot get that yes, and packaging on your own guesses is
the failure this skill exists to prevent. In that case write the summary to `<output>/<job name>-SUMMARY.md`, list the
questions that are still open, and **stop without building the folder or the archive**. Say that this is why you stopped.
The only exception is when the user's request already gave every value in the list above: then state each one in the summary
and go on.

## Phase 3: Build the package folder
Create `<output>/<job name>/` in the user's project folder (ask where if it is unclear; default: the folder of the
input files' parent, so the user can find it):

```
<job name>/
  job.yaml          the YAML, with relative input paths (input/...)
  input/            copies of every input file, the same file names
  README.md         the commands for the machine (Phase 5)
```

Rules for `job.yaml`:
- Start from the method's example. Keep every key the example has, set the values from Phase 1, remove keys that stay at
  their default if the example marks them as optional.
- Input paths: `input/<file>`, relative to `job.yaml`. Copy each file into `input/`; never link.
- `workdir`: `{home}/...` with `{replica}`, no spaces or shell characters.
- Keep `schema: 1` and `method:` as the first keys, as in the example.
- opes with a membrane: add `type: membrane` under `system:`. Leave the key out for `solution` (the default).
- Write `machine: <name>` whenever the user named a machine, so that the job is pinned to it and `submit` refuses another one.

## Phase 4: Check locally (no engine runs)
1. Confirm every input file exists in `input/` and is non-empty.
2. If the local `machines.yaml` has the target machine, run
   `mdjobs validate <job name>/job.yaml --machine <machine>` and fix every error before continuing. Warnings are shown to the
   user. If the `mdjobs` script does not start (`ModuleNotFoundError`), use the repo's venv Python with the source on the path:
   `PYTHONPATH=<repo>/src <repo>/.venv/bin/python -m mdjobs validate ...`. If an error comes from the input files themselves
   (for example a residue range outside the solute), do not edit the user's range: report it and ask. If `machines.yaml` is missing or lacks the machine, say that `validate` was not run, and why. Do not invent a machine
   entry.
3. Do not run `build` or `submit` on the local machine: the job directory belongs on the cluster.

## Phase 5: Package and write the commands
1. Write `README.md` in the job folder with the commands for the machine, using this structure:
   ```bash
   tar -xzf <job name>.tar.gz
   cd <job name>
   mdjobs validate job.yaml
   mdjobs build job.yaml
   mdjobs submit job.yaml --smoke
   mdjobs submit job.yaml
   ```
   Say, in the README and in the chat: the smoke run first; the first real submit only after the smoke run looks right
   (`status` and `logs/`); another replica is submitted with `mdjobs submit job.yaml --rep 3` (it writes `job_rep3.yaml`
   next to `job.yaml` and submits that; the workdir follows), and `mdjobs clone job.yaml --replica 2-3` only writes the files.
2. Create the archive from the parent folder, so that it unpacks to one folder:
   ```bash
   tar -czf <job name>.tar.gz <job name>
   tar -tzf <job name>.tar.gz
   ```
   Show the listing to the user: every input file must appear, and nothing else.
3. Report: the archive path, its size, the machine, the workdir after `{home}` is replaced, the length and the SLURM time, what
   was checked, and what was **not** checked (for example, no real engine has run).

## Things to flag to the user (only if relevant)
- A length that is not a multiple of the segment length: the last short segment counts as done (user guide §6).
- A machine without `scratch` means the job runs in place (no staging).
- opes with `system.type: membrane`: the semi-isotropic NPT stages have not run on a real engine. Say so in the summary.
- Every default you proposed, and any value you could not check against the engine manual.
