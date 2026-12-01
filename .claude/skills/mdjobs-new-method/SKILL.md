---
name: mdjobs-new-method
description: Add a new simulation method plugin to mdjobs (e.g. Pep-GaMD, funnel OPES, umbrella sampling, REST2). Interviews the user, writes the method card, stops for approval, then scaffolds, implements and tests the plugin with no core edits.
disable-model-invocation: true
---

# /mdjobs-new-method $ARGUMENTS

You are adding the method `$ARGUMENTS` to mdjobs (CLAUDE.md §3.5). Follow the phases strictly, in order. The approval stop
in Phase 2 is mandatory: no scaffolding and no code before the user approves the method card.

Repository rules that override everything else (CLAUDE.md §2): never touch `gamd_pipeline/`, `md_pipeline/` or
`opes_pipeline/`; never edit another method's folder; never change `core/` or the plugin/stage interfaces without approval;
`validate`, `build`, `submit` and `status` never call an engine; tests never run real engines.

## Phase 0: Read
1. Read `CLAUDE.md` (§2 rules, §3 architecture, §3.2 stage types, §3.4 conformance, §9 testing) and `docs/ADDING_A_METHOD.md`.
2. Read `docs/architecture.md`, `docs/methods.md`, `docs/PROGRESS.md` (open items) and `docs/DEVIATIONS.md` (existing deviations).
3. Run `mdjobs methods` and `mdjobs machine`. Note which engines and capabilities the user's machines actually have.
4. Read the plugins most similar to the new method: `src/mdjobs/methods/{cmd,gamd,opes}/` (their `plugin.py`, `stages.py`,
   `config.py`, `METHOD.md`, `conformance.yaml`). Read `src/mdjobs/methods/_template/` as the model.
5. List the reusable building blocks (`src/mdjobs/blocks/**`), the engines (`src/mdjobs/engines/`) and the stage types in
   `src/mdjobs/core/stages.py`. If the protocol is a legacy one, read its section in `docs/LEGACY_SPEC.md` and the cited legacy files.
6. **Trust the code over the design docs.** `docs/ADDING_A_METHOD.md` §5 sketches a `prepare:` key and `from_state` for
   everything; the code today has `opes.start:` and the Amber/GROMACS chains as Python blocks. Write the method card against
   what exists, and name any missing piece as a new block or a core proposal.

## Phase 1: Interview (no code yet)
Ask the questions in `docs/ADDING_A_METHOD.md` §2 that the user has not answered yet, a few at a time, and never guess:
1. Scientific question and the observable or free energy that should come out.
2. Engine and machines. Is the needed module or feature present on each machine (e.g. PLUMED funnel, `-multidir`)?
3. Starting structure: which earlier job or state, and which system type (solution, membrane; substrate copies).
4. Collective variables, or a CV-free method. For each CV: atoms or residues, units, expected range.
5. Bias or acceleration parameters (barrier, pace, sigma, boost sigma0, force constants, pull speed, windows).
6. Length, number of walkers, windows or replicas, seeds.
7. Restart semantics: what must stay identical on resubmission, what may change.
8. Outputs to keep and the analysis needed (FES, kinetics, paths, frames).
9. Sanity checks: what result would mean "this run is broken".
10. References the user wants followed.

Rules for values:
- When you propose a value, label it **"agent proposal, unconfirmed"** and give the reason.
- Any engine or PLUMED keyword that cannot be checked against the manual of the version the user runs is marked
  **"unverified"**, and the validation plan must include a smoke run that verifies it.
- Do not "improve" a default silently. Defaults that are agent-chosen stay flagged as such (CLAUDE.md §2 rule 2).

## Phase 2: Method card, then STOP
1. Write the method card as a draft at `<scratchpad>/<name>/METHOD.md`, using the template in `docs/ADDING_A_METHOD.md` §1:
   scientific question, method and references, engine and capabilities, starting point, stage plan (with stage types from
   CLAUDE.md §3.2), YAML block, defaults and provenance, identity fields, outputs and analysis, sanity checks and failure
   modes, validation plan, open questions. Do not create `src/mdjobs/methods/<name>/` yet: `mdjobs dev new-method` refuses to
   write into a folder that already exists, so the scaffold must come first (Phase 3). Show the card's full path to the user.
2. In the summary, list separately:
   (a) blocks that will be reused, by path;
   (b) new blocks to add under `src/mdjobs/blocks/`, with their unit tests;
   (c) any change to `core/`, to the plugin contract or to the stage types. **Every (c) item needs its own explicit approval
       and lands first, as a separate commit with tests** (CLAUDE.md §3.5, rule 7).
3. Show the user the summary and **wait for explicit approval**. Revise until approved. Do not start Phase 3 on a guess.

## Phase 3: Implement (only after approval)
1. Scaffold. Pick the engine and the stage pattern from the card:
   ```bash
   mdjobs dev new-method <name> --engine mock|amber|gromacs|gromacs_plumed --kind engine|segmented|checkpointed|generate-check|probe|all
   ```
   It copies `methods/_template`, keeps only the selected stage features, renames everything and writes a test stub at
   `tests/methods/<name>/test_<name>_scenarios.py`. It refuses to overwrite an existing folder or stub. The scaffolded stages
   still call the mock engine's operations: replace them with the real blocks for the chosen engine before the conformance
   tests can pass (the CLI says so for non-mock engines).
2. Copy the approved draft over the scaffolded `src/mdjobs/methods/<name>/METHOD.md` (replacing the template stub).
3. Implement in the order of `docs/ADDING_A_METHOD.md` §3:
   - `config.py`: pydantic model, `extra="forbid"`, units in field names, validators for ranges and masks. Compose the shared
     models (`JobBase`, `system`, `md`, sanity, gate, slurm, staging); never copy them.
   - `stages.py`: compose blocks and stage types. Add missing generic pieces under `blocks/` with unit tests. A missing stage
     type or engine feature means **stop and propose a core change**.
   - `templates/`: engine inputs in `@TOKEN@` format, with a header comment naming the method and version. Plain and commented,
     because the user edits them by hand (CLAUDE.md §2 rule 6).
   - `plugin.py`: `validate`, `build`, `stages`, `identity`, `outputs` (every restart and result pattern: this drives staging,
     resume and status), `progress`, optional `cli()` for analysis (`analysis.py`).
   - `conformance.yaml`: the hints the generic conformance tests need (example file, identity mutation, length mutation,
     `kind:` markers that match the selected stages). Keep the `_template` format.
   - `examples/*.yaml`: at least one per variant, each validating against a `machines.yaml` entry that has the capability.
4. Scenario tests in `tests/methods/<name>/`: normal run, resume after each stage, wall-time stop (exit 4 where applicable),
   failure detection, golden files for generated inputs. Extend the mock engine (`tests/mocks/`) only as far as the new flags
   and outputs require, and only with the new flags tested.
5. Docs: complete `METHOD.md`; a row in `docs/DEVIATIONS.md` if it replaces legacy behaviour; regenerate the reference with
   `mdjobs dev yaml-reference`; update `docs/methods.md` and `docs/PROGRESS.md`.
6. Update the `/mdjobs-new-job` skill (`.claude/skills/mdjobs-new-job/SKILL.md` and its copy in `skills/`, if both exist) so
   that it can package jobs of the new method. In the same change, add the new method to: the frontmatter description
   and Phase 0 (the list of methods); Phase 1 item 1 (method choice), item 2 (the engine capability the machine needs),
   item 4 (the input files to ask for), item 5 (system type and ranges) and item 6 (the method settings, with the example's
   values as unconfirmed proposals); the Phase 3 YAML rules (keys specific to the method); and "Things to flag" (anything
   unverified on a real engine). Copy the questions from the method card's YAML block, never from memory. Keep both copies identical.
7. Never edit `gamd_pipeline/`, `md_pipeline/`, `opes_pipeline/`, or another method's folder, unless the user asks.

## Phase 4: Verify
1. `pytest -q`. The conformance suite must pass for every registered method, not only the new one.
2. `ruff check` and `ruff format --check` (line length 120).
3. For every new example: `mdjobs validate <example>` and `mdjobs build <example>` into a scratch workdir (no engine calls).
4. `mdjobs submit <example> --print` for each machine that has the capability, and confirm it is refused for machines that lack it.
5. Check that the `/mdjobs-new-job` skill names the new method and asks for its inputs and settings (Phase 3, step 6).
6. Walk the definition of done in `docs/ADDING_A_METHOD.md` §4. Anything not verified goes into the report, not hidden.

## Phase 5: Commit and report (commit only if the user asks)
- Small commits with imperative subjects. A core change, if any, is its own earlier commit.
- Report to the user:
  - what was added: files, blocks, any approved core change;
  - which defaults are unconfirmed and which keywords are unverified;
  - the exact first smoke-run command on a real machine, for example `mdjobs submit <example> --smoke`, and what to look at
    in its output (`[run ]`, `[gate]`, `[watch]` lines and the exit code).
