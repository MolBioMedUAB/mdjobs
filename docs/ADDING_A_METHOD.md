# Adding a method to mdjobs

This is the procedure that the `/mdjobs-new-method` Claude Code skill (`.claude/skills/mdjobs-new-method/SKILL.md`) follows. A method is a plugin folder
`src/mdjobs/methods/<name>/` (CLAUDE.md §3). It is built from existing blocks, it passes the conformance suite, and the core is
not edited. How the code is organised today: [architecture](architecture.md).

Note: the `prepare:` key used below (and its `from_state`) is part of the design but does not exist in the code. Today `opes`
has its own `start:` block, and the Amber and GROMACS preparation chains are reused as Python blocks.

## 1. Method card (`src/mdjobs/methods/<name>/METHOD.md`), written and approved BEFORE any code

```markdown
# <name> — one-line purpose

## Scientific question
What the method answers for this project (e.g. "free-energy profile of arachidonate entry from the membrane to the Fe site").

## Method and references
Algorithm in 3–6 sentences. Primary references (DOI). The engine/PLUMED manual pages for the exact keywords used,
with the engine version they were checked against.

## Engine(s) and capabilities
e.g. gromacs_plumed (GROMACS >= 2026.4, PLUMED >= 2.10 with module X). Mark keywords that are unverified on the user's builds.

## Starting point
prepare.chain (amber_standard | gromacs_standard | none) and/or from_state (which files, from which kind of job).

## Stage plan
| # | stage name | stage type (CLAUDE.md §3.2) | engine call / Python | inputs | outputs | done marker | restart files |

## YAML block
The full example block with every field, its unit and its default.

## Defaults and provenance
| field | default | provenance: literature (DOI) / user decision (date) / legacy script / agent proposal — unconfirmed |
Every default must appear here (checked by conformance test 8).

## Identity fields
Fields whose change refuses a rerun, and why.

## Outputs and analysis
Files written; `mdjobs analyse <name> ...` subcommands; how results are reweighted or summarized; convergence criteria.

## Sanity checks and failure modes
What can go wrong physically or numerically and how the runner detects it (e.g. ligand leaves the funnel, walker stuck).

## Validation plan
1. Mock scenarios (list).
2. Smoke run on a real engine (which machine, how long, what to check).
3. Known-answer or literature test, if any.

## Open questions for the user
```

## 2. Interview questions (ask all that the user has not answered; never guess physics)
1. What is the scientific question, and which observable or free energy should come out?
2. Which engine, and on which machines (`machines.yaml` capabilities)? Is the needed module or feature present (e.g. PLUMED funnel, `-multidir`)?
3. Starting structure: which earlier job/state, and what system (solution, membrane; ligand/substrate copies)?
4. Collective variables, or a CV-free method? For each CV: atoms/residues, units, expected range.
5. Bias or acceleration parameters (barrier, pace, sigma, boost sigma0, force constants, pulling speed, windows).
6. Length, number of walkers/windows/replicas, seeds.
7. Restart semantics: what must be identical on resubmission, what may change.
8. Outputs to keep (stride, groups), and the analysis needed (FES, kinetics, paths, frames).
9. Physical sanity checks: what result would mean "this run is broken".
10. References the user wants followed.

## 3. Implementation checklist (in this order)
1. `mdjobs dev new-method <name> --engine <e> --kind <pattern>` (copies `methods/_template`).
2. `config.py`: a pydantic model with `extra="forbid"`, units in field names, validators for ranges and masks.
   Reuse the core and block models (`system`, `md`, `prepare`, `sanity`, `slurm`, `staging`); never copy them.
3. `stages.py`: compose blocks and stage types. A missing generic piece is added under `blocks/`, with its own unit tests.
   A missing stage type or engine feature → **stop and propose a core change** (CLAUDE.md rule 7).
4. `templates/`: engine inputs in `@TOKEN@` format, with a header comment saying which method/version wrote them.
5. `outputs()`: every restart and result pattern (this drives staging, resume and status).
6. `identity()`, `progress()`, optional `cli()` for analysis. If the run reads files that `build()` does not copy into
   `inputs/`, return them from `external_inputs()` and open them through `ctx.local(path)`, so that staging copies them.
7. `examples/*.yaml`: one per variant, valid against a real-looking `machines.yaml` entry.
8. Tests in `tests/methods/<name>/`: scenarios (normal, resume after each stage, wall-time stop, failure detection),
   golden files for generated inputs. Extend the mock engine if the method uses new engine flags.
9. Docs: `METHOD.md` complete; a `docs/DEVIATIONS.md` row if it replaces legacy behavior; `docs/yaml_reference.md` regenerated.
10. Update the `/mdjobs-new-job` skill: the method list, the engine the machine needs, the input files and settings to ask for, the
    YAML keys specific to the method, and what is unverified.

## 4. Definition of done
- `pytest -q` passes, including `tests/conformance` for the new method and all existing ones.
- `mdjobs validate` and `mdjobs build` work on every example, with no engine call.
- `mdjobs submit --print` shows a sensible sbatch for each machine that has the capability, and is refused for the others.
- The method card lists every default with its provenance. Unverified engine keywords are listed as such, together with
  the smoke run that will verify them.
- The `/mdjobs-new-job` skill lists the new method and asks for its inputs and settings.
- Final report to the user: what was built, what is unverified, the exact smoke-run command to try first.

## 5. Sketch: how a planned method maps onto the design (substrate entry with funnel OPES)
```yaml
schema: 1
name: acd_entry_funnel_rep1
method: funnel_opes
machine: csuc
replica: 1
workdir: /home/uabqut17/md/alox5_membrane/entry/funnel/rep{replica}
system: {top: ../gmx/alox5_mem.top, gro: ../gmx/alox5_mem.gro, ndx: ../gmx/alox5_mem.ndx}
prepare: {chain: none, from_state: {dir: ../cmd_rep1_gmx, prefix: equil}}
funnel_opes:
  ligand: {resname: ACD, copy: 1}            # which substrate copy is biased
  funnel: {axis_from: "protein CA near portal", axis_to: "FE1", radius_nm: 1.0, ...}   # PLUMED FUNNEL module (check build)
  cvs: [funnel_projection, funnel_extent]
  bias: {type: opes_metad, barrier_kj: 60, pace: 500}
  walkers: 4                                  # MultiWalkerStage
prod: {ns: 500, save_ps: 20}
```
Stages: Probe (PLUMED module present) → Generate (plumed.dat from blocks/plumed) → MultiWalker (`-multidir`, checkpointed).
New blocks needed: `cvs/funnel.py` and the multi-walker launch in the GROMACS adapter (a core interface already exists in M0).
Everything else is reused. All numbers in this sketch are placeholders to show the shape; they are not proposals.
