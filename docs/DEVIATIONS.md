# Intentional deviations from the legacy pipelines

Every behavior change relative to `gamd_pipeline/`, `md_pipeline/` or `opes_pipeline/` gets one row. Rows marked
*decided* were agreed with the user before coding started. Add new rows as *proposed* and ask the user.

| # | area | legacy behavior | new behavior | reason | status | test |
|---|---|---|---|---|---|---|
| 1 | Amber inputs | `render_inputs.py` re-renders `inputs/` at every start | rendered once at `build`; runner warns on hand-edited inputs (sha256) | the user edits inputs by hand on the cluster | decided | |
| 2 | exit codes | 3 = gate failed (Amber) **and** wall-time stop (OPES) | 3 = gate stop, 4 = wall-time stop/resubmit, 2 = config refused | one meaning per code across protocols | decided | |
| 3 | gate in chains | every chained job re-runs the gate and exits 3 | gate verdict stored in `state.json`; chained jobs exit 3 at once unless the config changed | same outcome, no repeated parsing | decided | |
| 4 | identity | `run_config.txt` compares paths only; OPES compares nothing | `identity.json` adds the sha256 of topology/coordinates; OPES CV/barrier/monitor fields refused on change | the README rule "same BARRIER/FIRST/LAST on resubmission" was never enforced | decided | |
| 5 | Amber stages | `@NSTLIM_PROD@` / `@NTWX_PROD@` assume 2 fs; GROMACS step counts hard-code dt | computed from each template's own dt | correctness if a template dt changes; parity at the legacy dt | decided | |
| 6 | cmd protocol | separate `md_pipeline` (fixed prefix, MC barostat, 08_Long, no sanity/gate) | shared Amber engine + optional 08_Long | one code path for cmd and GaMD | decided | |
| 7 | system specifics | FE1 marks the protein end; Fe report hard-coded; MCPB net-charge warning hard-coded | `protein_end_resname`, `site_report`, `allowed_grompp_warnings` in YAML | system-agnostic core (FLAP, complexes) | decided | |
| 8 | OPES from_state | `setup_helix_cv_run.sh` copies files and prints an sbatch line | `start.mode: from_state` in the job YAML; `build` does the copy | one YAML per job | decided | |
| 9 | OPES seed | `run_opes_gmx.sh` default −1 (random); the setup script used `REP*100000+1` | default `replica*100000+1`; −1 allowed | reproducible replicas | decided | |
| 10 | staging | only the OPES wrapper stages through `$SCRATCH` | staging layer for all protocols, with an Amber whitelist | Amber jobs on the HPC need it too; **new, untested** | decided | |
| 11 | analysis | `analyse_colvar.py` documents `--cv2` but lacks it; `blk.sh` assumes the 1D layout; cpptraj files hard-code residue numbers | `--cv2` implemented; columns read from `#! FIELDS`; masks generated from the job | 2D OPES and other systems | decided | |
| 12 | membrane 08_Long | does not exist | new template from membrane 07 (dt 0.004, gamma_ln 2.0, ntpr 2500, ntwr 250000, ntwx from traj_ps) | cmd long stage for membranes | decided (unvalidated until a smoke run) | |
| 13 | cmd barostat | md_pipeline 07/08 used Monte Carlo | Berendsen for all protocols and systems; mc allowed for cmd with a warning | one barostat everywhere; Berendsen preferred by the Lipid21 author for membranes; MC with GaMD unverified | decided | |
| 14 | cmd gate | md_pipeline had no gate before 08_Long | gate on by default (can be disabled) | stop unstable systems before the long stage | decided | |
| 15 | machine capabilities | scripts assume the engines exist | profiles declare `capabilities` and `filesystem`; validate refuses impossible combinations (e.g. results_to: data on mirfakts) | three machines with different engines and layouts | decided | |
| 16 | PLUMED input | make_plumed.py hard-codes ALPHARMSD + OPES explore | builder library (CVs, biases) + raw template; helix preset byte-identical to legacy | new PLUMED methods | decided | golden: helix preset |
| 17 | Amber CPU engine | run_MD.slurm switches to `mpirun … pmemd.MPI` when the binary exists | plain `pmemd`; explicit `pmemd_cpu` per machine optional | pmemd.MPI fails on most of the user's machines | decided | |
| 18 | machines | module loads, paths and $SCRATCH/$DATA logic hard-coded per script | one `machines.yaml` with detect rules; machine auto-detected; `{home}`/`{data}`/`{scratch}` placeholders in job YAMLs | three machines with different modules and filesystems; portable job YAMLs | decided | |
