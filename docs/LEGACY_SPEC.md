# Legacy behavior specification

This file condenses what the three legacy pipelines do, so that the Python port reproduces it. The legacy files are the
source of truth. Where this text and the code disagree, the code wins: fix this file and tell the user.
"⚠" marks an inconsistency or hidden assumption in the legacy code. Each needs a decision, recorded in `docs/DEVIATIONS.md`.

## A. Amber, shared by `cmd` and `gamd` (source: `gamd_pipeline/run_MD.sh`, `scripts/*.py`, `templates/`)

### A1. Rendering (`render_inputs.py`)
Templates are `templates/<solution|membrane>/NN_Name.in`. Tokens:

| token | value |
|---|---|
| `@TEMP@`, `@CUT@` | `f"{x:.1f}"` |
| `@SOLUTE_MASK@` | `:1-NSOLUTE` |
| `@SOLUTE_HEAVY@` | `:1-NSOLUTE & !@H=` |
| `@RESTR_BB@` | `:P@CA,C,N`, prefixed by `:H \| ` when het residues are set |
| `@RESTR_CA@` | `:P@CA`, prefixed the same way |
| `@DESC_*@` | description strings (copy them verbatim) |
| `@PROD_NS@` | prod_ns |
| `@NSTLIM_PROD@` | `prod_ns*500000` |
| `@NTWX_PROD@` | `round(traj_ps*500)` |
| `@BAROSTAT@` | mc → `' barostat=2,'`; berendsen → solution `' barostat=1, taup=1.0,'`, membrane `' barostat=1,'` |
| `@BARO_TEXT@` | `Monte Carlo` / `Berendsen` |

Any unresolved `@[A-Z_]+@` is an error. Ranges must match `\d+-\d+`; `het` may be `none`.
⚠ `@NSTLIM_PROD@` and `@NTWX_PROD@` assume dt = 2 fs. Compute them from the template's own `dt` instead, with a parity test at 2 fs.
⚠ Legacy re-renders `inputs/` at **every** start, which overwrites hand edits. The port renders at build (CLAUDE.md rule 6).

### A2. Topology (`topo_info.py`, `gamd_inputs.py`)
- The parm7 sections that are used are `POINTERS` (NATOM = [0], NRES = [11]), `RESIDUE_POINTER` and `RESIDUE_LABEL` (4-character fields).
- Solvent = `WAT HOH SOL TIP Na+ K+ Cl- Li+ Rb+ Cs+ F- Br- I-`. NSOLUTE = index of the first solvent residue. All
  residues after it must be solvent, otherwise NSOLUTE cannot be detected (error). Ca2+/Mg2+/Zn2+ count as solute.
- `--check`: each range must satisfy `1 ≤ a ≤ b ≤ NSOLUTE`. Print the residue names and numbers at both edges and the atom range; print the residue after the solute.

### A3. Stage discovery and engines (`run_MD.sh`)
- Stages are `inputs/[0-9][0-9]_*.in` in name order. Prefix < `PROD_PREFIX` (07) = setup stage. Prefix == 07 = the production/equilibration stage.
  There must be ≥ 1 setup stage and exactly one 07 stage.
- Engine: the **first setup stage runs on the CPU** (`pmemd_cpu`), all others on the GPU. `cpu_stages` (name prefixes) forces the CPU.
  In SLURM, `pmemd_cpu = "mpirun -np $SLURM_CPUS_PER_TASK $AMBERHOME/bin/pmemd.MPI"` when that binary exists.
  ⚠ Port: plain `pmemd` by default; `pmemd.MPI` is never selected automatically (it fails on most of the user's machines). An explicit `pmemd_cpu` in `machines.yaml` overrides.
- A setup stage is NPT if its input matches `ntp=[123]`. Only NPT setup stages may use box-change restarts.
- Chunked stages: names ending in `_<suffix>` with a suffix in `chunked_stages` (default `Density`) run `dens_chunks`
  (5) times as `NAME_001 … NAME_005`, all from the same input, each starting from the previous restart.

### A4. One stage run (`run()`)
1. If `NAME.done` exists, skip it, but the stage ordinal still increments.
2. Write `NAME.mdin` from the input with `ig=-1` → `ig = replica*100000 + offset + ordinal` (offset 0, GaMD 9000) and an optional `nstlim` override.
   The ordinal is a global 1-based counter over every `run()` call in order, skipped stages included.
   Production segments reset it to the value after the setup stages before counting (so a gate extension re-counts the same numbers).
3. Argv: `ENGINE -O -i NAME.mdin -o NAME.out -p PRMTOP -c CRD -r NAME.rst7 [-ref CRD if the mdin matches (^|[ ,])ntr=1] [-x NAME.nc if imin=0] -inf NAME.mdinfo`.
   Engine stdout and stderr go to `NAME.log`. The restraint reference is the stage's own start coordinates, including after a box restart.
4. Watchdog (sanity on, MD stages only): every `watch_s` seconds, if `NAME.out` contains `****`, kill the engine.
5. Box-change stop: the message `Periodic box dimensions have changed too much` in `.log` or `.out`.
   - If retries are allowed (NPT setup stage), fewer than `max_box_restarts` (5) have been used, and `NAME.rst7` is newer than `NAME.mdin`:
     move `NAME.rst7` to `NAME.boxrestartK.rst7` and re-run the whole stage from that file.
   - Otherwise exit 1 with advice: use `cpu_stages`.
6. A non-zero engine rc → exit 1, printing the last 15 lines of `.log` and 30 of `.out`.
7. A missing or empty `NAME.rst7` → exit 1. Lines matching `NaN` (non-alphabetic on both sides) or `vlimit exceeded`, excluding lines that contain `MC Barostat`, → exit 1.
8. Sanity (MD stages): any `****` in `.out` → rename `NAME.rst7` to `NAME.rst7.FAILED` and exit 1.
   For the 07, GaMD-equil and GaMD-prod stages, the per-step `Density` values before `A V E R A G E S` must lie within
   [density_min, density_max] (0.90–1.20). The `AVERAGES` block is deliberately not used (it hides blow-ups).
9. `finish`: `coords/NAME.rst7` (copy) and `coords/NAME.pdb` (cpptraj `parm/trajin/[strip !(mask)]/trajout pdb`; a cpptraj failure only warns), then `touch NAME.done`.

### A5. Production segments
- `dt` comes from the 07 input. Steps per ns = `1000/dt`.
- Segments `07_Prod_NNN` of `min(left, seg_ns)` ns, each starting from the previous restart, GPU, no box retry.

### A6. Stabilization gate (`check_equil.py`, run after 07)
- Parse every `07_Prod_[0-9][0-9][0-9].out` (sorted): per-step blocks `NSTEP … TIME(PS) … TEMP(K)` + `EPtot`, `VOLUME`, `Density`, stopping at `A V E R A G E S`.
  When the time axis restarts in the next file, offset it so the series stays continuous.
- Window = the last `window_ns` (75). Split it into `blocks` (6) equal blocks. Fit an OLS slope of the block means against block-centre time.
  drift = slope × window. t-critical values come from the table in the script, df = blocks − 2.
- An observable passes if `|drift| ≤ tcrit·SE·window` (not significant) **or** the drift is small:
  rel tol EPtot 5e-4, VOLUME/Density 1e-3, |TEMP drift| ≤ 0.5 K. In addition `|mean TEMP − target| ≤ 1 K`.
- Exit 0 PASS, 1 FAIL, 2 not evaluable (too little data, empty block). The table goes to `07_Prod.equil_check.txt`.
- Extension: `have` = number of finished segments. target = max(have·seg_ns, prod_ns). If `target + seg_ns − prod_ns ≤ extend_ns`,
  run production to `target + seg_ns` and re-gate. Otherwise stop with legacy exit 3 (port: 3).
- `gate.enabled: false` skips the gate. Smoke runs skip it.

### A7. Config snapshot
`run_config.txt` = `SYSTEM MODEL_PRMTOP MODEL_INPCRD PROT_RES HET_RES NSOLUTE TEMP CUT BAROSTAT TRAJ_PS SEG_NS PROD_PREFIX`.
A rerun with a different snapshot is refused unless `ALLOW_CONFIG_CHANGE=1`. The port extends this into `identity.json` (CLAUDE.md §6).

### A8. Smoke run (legacy `DRY_RUN=1`)
- Runs in `./dryrun` with seg_ns = 1. In every input: `maxcyc=20 ncyc=10 nstlim=20 ntpr=10 ntwr=20 ntwx=10`. dens_chunks = 1. A single 20-step 07 segment. No gate.
- GaMD equil: `ntcmd=40 nteb=40 ntave=20 ntcmdprep=20 ntebprep=20 nstlim=80 ntpr=10 ntwx=10 ntwr=80`.
- GaMD prod: `ntave=20 nstlim=40 ntpr=10 ntwx=10 ntwr=40`, one segment of 40 steps.

## B. GaMD (`gamd_inputs.py`, end of `run_MD.sh`)

- Refused: `barostat=mc` (before anything runs) and `dt > 0.0025` (no HMR GaMD). Only a warning if the 07 input has `barostat=2`.
- `ntave = ceil(4·NATOM/10000)·10000`, `ntcmd = cmd_aves·ntave`, `nteb = eb_aves·ntave`, `ntcmdprep = ntebprep = prep_aves·ntave` (must be < ntcmd and < nteb).
- Start from the rendered 07 `&cntrl`. Everything after the namelist (`&ewald`) is copied unchanged.
  - NVT: remove `barostat taup pres0 comp csurften gamma_ten ninterface` and set `ntb=1 ntp=0`.
  - Always remove `ntr restraint_wt restraintmask nmropt` and set `imin=0 irest=1 ntx=5 ntt=3`.
  - `ntwx = round(traj_ps/dt)`, `ntpr = round(10/dt)`, `ntwr = round(1000/dt)`.
- Equil (`09_GaMD_Equil.in`): `nstlim = ntcmd + nteb`, `irest_gamd=0`, `igamd` from the mode, `iE`, `ntave`, `ntcmd`, `nteb`, `ntcmdprep`, `ntebprep`, and `sigma0P` and/or `sigma0D` according to the mode.
  Prod (`10_GaMD_Prod.in`): `irest_gamd=1`, all window counts 0, `nstlim` placeholder (the driver overrides it).
- Modes: dual 3 (P,D), tot 1 (P), dih 2 (D), nb 4 (P), dualnb 5 (P,D).
- ⚠ `gamd_inputs.py --ensemble` defaults to `npt`, but `run_MD.sh` passes `GAMD_ENSEMBLE` (default `nvt`). **The effective default is nvt.**
- Run: before each GaMD stage `rm gamd.log`. After it, `mv gamd.log NAME.gamd.log`; if there is no gamd.log, warn.
  Seeds use offset 9000. The start file is `gamd.start` or the last 07 restart.
- Frozen boost parameters: if 09 is not done, remove `gamd-restart.dat` and `09_GaMD_Equil.gamd-restart.dat`. After 09, copy
  `gamd-restart.dat` to `09_GaMD_Equil.gamd-restart.dat`. It must exist, else exit 1.
  Before **every** production segment, copy the frozen file back to `gamd-restart.dat`. If pmemd rewrote it, keep a copy as `NAME.gamd-restart.dat` and log it.
- Production steps:
  - `SEGSTEPS = max(ntave, floor(seg_ns·1000/dt / ntave)·ntave)`
  - `TOTSTEPS = ceil(prod_ns·1000/dt / ntave)·ntave`
  - Segments `10_GaMD_Prod_NNN` of `min(left, SEGSTEPS)`.
- gamd.log (Amber 26.3, confirmed by the user): columns 1 ntwx, 2 total_nstep, …, 7 Boost-Energy-Potential, 8 Boost-Energy-Dihedral.
  dV = col7 + col8. Reweight only `10_GaMD_Prod_*.gamd.log`. The 09 log starts at step ntcmd + ntwx and must not be reweighted.

## C. `cmd` long stage (source: `md_pipeline/run_MD.sh`, `08_Long.in`)

- `08_Long_NNN` segments of `seg_ns` from the last 07 restart, using the **HMR topology**: 250000 steps/ns,
  `dt=0.004`, `gamma_ln=2.0`, `ntpr=2500`, `ntwr=250000`, `ntwx=25000` (100 ps). Isotropic coupling in solution. No restraints. GPU.
- Legacy md_pipeline differences that are **not** carried over: fixed file prefix `alox5_sol`, hard-coded masks,
  Monte Carlo barostat in 07 and 08, no sanity checks, no gate. The shared engine (A) replaces them. See CLAUDE.md §12.
- Note (README_pipeline): EPtot jumps by about 1.5 % at the 2 fs → 4 fs/HMR switch. Never compare absolute energies across the switch.

## D. GROMACS + PLUMED OPES (source: `opes_pipeline/run_opes_gmx.sh`, `make_plumed.py`, `mdp/`)

### D1. Defaults
T 310, prod 200 ns, unbiased 50 ns (0 = skip), heat 100 ps, density 500 ps, calpha 1000 ps, equil 5 ns,
em1 3000 / em2 10000 steps, save_ps 20, BARRIER 50 kJ/mol (setup script: 100), CV 172–198, CV2 off, MAXH 23.3,
MAXWARN 0, ALLOW_NETCHARGE 1, `PLUMED_NUM_THREADS=1`, `GPU_FLAGS="-nb gpu -pme gpu"`. Threads come from `SLURM_CPUS_PER_TASK`, else OMP, else 8.
Parallel flags: `-ntomp N` for an `*mpi*` binary, else `-ntmpi 1 -ntomp N`. `MPIRUN` is an optional prefix.
`PLUMED_NUM_THREADS=1` matters: with the GROMACS thread count, ALPHARMSD made mdrun about 160× slower (measured 0.7 vs 111 ns/day).

### D2. mdp templates and tokens
`@T@ @EM1_STEPS@ @EM2_STEPS@ @HEAT_STEPS@ (heat_ps/0.002) @HEAT_PS@ @HEAT_RAMP_PS@ (0.8·heat_ps, %g) @DENS_STEPS@ @CA_STEPS@ (…/0.002)
@EQUIL_STEPS@ @PROD_STEPS@ @UNB_STEPS@ (ns·1000/0.004) @XTC_STRIDE@ (save_ps/0.004)`. Steps are rounded with `int(x+0.5)`.
⚠ The step formulas hard-code dt, independently of the `dt` line in each mdp. The port reads dt from the template and asserts parity.
Ensembles:
- em1: steep, POSRES
- em2: steep, no restraints
- heat: NVT sd, annealing 10 → T, gen-vel 10 K, gen-seed −1, POSRES, 2 fs
- density: NPT C-rescale, POSRES, 2 fs
- calpha: NPT, POSRES_CA, 2 fs
- equil: NPT, unrestrained, 4 fs, solute xtc
- unbiased and prod: **NVT**, 4 fs (HMR topology), solute xtc

### D3. Stage function
- Skip when `<stage>.gro` exists. Fill the mdp.
- If there is no `.tpr`: `grompp -f -c PREV -r PREV [-t PREV.cpt] -p TOP -n NDX -o`.
- `mdrun -s -deffnm -cpt 15 [-cpi X.cpt -append]`, plus GPU flags for md stages only (none for em). There is no `-maxh` in these stages.
  A missing `.gro` afterwards → error. Then run the site report.
- Chain:
  - em1 ← gro
  - em2 ← em1
  - heat ← em2
  - density ← heat (+ cpt)
  - calpha ← density (+ cpt)
  - equil ← calpha (+ cpt)
  - unbiased ← equil (+ cpt, no `-r`)
  - prod ← unbiased if `unbiased.gro` and `unbiased.cpt` exist, else equil; `PREPROD=0` → `START`

### D4. grompp warning policy
Run with `-maxwarn 999`. Count lines matching `^WARNING [0-9]`. Allowed = MAXWARN + (number of lines containing
`Ewald electrostatics in a system with net charge` if ALLOW_NETCHARGE). More warnings than allowed → print the log and fail.
The port generalizes this into named allowed warnings (`net_charge`).

### D5. Preflight
`gmx --version` must start. On `GLIBCXX`/`CXXABI` errors, search `LIBSEARCH` roots (`/prod /opt /apps /usr/local /software`,
maxdepth 6) for a `libstdc++.so.6` containing `GLIBCXX_3.4.32`, prepend it to `LD_LIBRARY_PATH` and retry. Otherwise exit 1 with module advice.
The unbiased and prod stages require `--version` output matching `*lumed support:*enabled*`.

### D6. PLUMED variant probe (`pick_variant`)
For gly in (HA1, HA2) and arg in (`helix.lessthan`, `helix`): write plumed.dat into `ptest/`, run
`mdrun -s ptest.tpr -deffnm ptest -nsteps 2 -plumed plumed.dat -ntomp 4 [-ntmpi 1] -nb cpu -pme cpu`.
The first combination that produces a non-empty `ptest/COLVAR` wins and is written as `"<gly> <arg>"` to `plumed_variant.txt`.
If none works, exit 1. from_state jobs reuse the source's `plumed_variant.txt`.

### D7. Unbiased and production
- unbiased: grompp from equil.gro + equil.cpt.
  - Resume if `unbiased.cpt` and the variant file exist (`--restart`, `-cpi -append`).
  - Else probe, and remove `unbiased_colvar.dat`.
  - `make_plumed --monitor --state-stride 5000`, then `mdrun -plumed plumed.dat -cpt 15 -maxh <left>`.
  - More `Run time exceeded` lines in the log than before the run → wall-time stop (legacy 3, port 4).
- prod:
  - `.prod_done` → nothing to do.
  - The seed is written as `ld-seed` into prod.mdp only when `prod.tpr` does not yet exist.
  - Resume if `prod.cpt`, `State.data` and the variant file exist. Else probe if needed and remove `COLVAR Kernels.data State.data`.
  - `make_plumed --barrier --temperature --state-stride 5000 [--restart]`, then mdrun with `-maxh`.
  - Wall-time stop → 4. Success → `touch .prod_done`.
- `maxh_left = max(0.1, MAXH − elapsed_h since job start)`.

### D8. plumed.dat (`make_plumed.py`; reproduce byte-for-byte)
- Protein atoms = atoms before the first `FE1` residue (port: `protein_end_resname` / explicit count).
- `molinfo_helix.pdb` holds N, CA, CB, C and O, plus the Gly `HA3` renamed to the variant's gly name. Residues are
  limited to [min(all used ranges) − 12, max + 12]. Residue names are mapped: HIE/HID/HIP → HIS, CYX/CYM → CYS, ASH → ASP, GLH → GLU, LYN → LYS.
  The PDB serial is the gro index (must be < 100000).
- Lines, in order:
  1. `RESTART` (only when restarting)
  2. `WHOLEMOLECULES ENTITY0=1-nprot`
  3. `MOLINFO`
  4. `helix:` ALPHARMSD `TYPE=DRMSD LESS_THAN={RATIONAL R_0=r0 NN=8 MM=12}`
  5. `helix2:` (2D only)
  6. `w<start>:` six-residue windows, starts from lo to hi − 5
  7. `hm_<lo>_<hi>:` monitors (a monitor identical to the CV1 range is dropped)
  8. `ee: DISTANCE` (first/last CA of the ee range), `rg: GYRATION TYPE=RADIUS`
  9. `OPES_METAD_EXPLORE ARG=<cv1>[,<cv2>] PACE BARRIER TEMP SIGMA=ADAPTIVE SIGMA_MIN=<one per CV> FILE=Kernels.data STATE_WFILE=State.data STATE_WSTRIDE [STATE_RFILE=State.data]`
  10. `PRINT … FILE=COLVAR` with `ARG=cvs,monitors,ee,rg,opes.bias,opes.rct,opes.zed,opes.neff,opes.nker`
  11. `FLUSH`
  Monitor mode replaces 9–10 with `PRINT` to `unbiased_colvar.dat` (and the windows to `unbiased_windows.dat`).
- CV arguments get the `.lessthan` suffix when the variant arg ends in `.lessthan`.

### D9. from_state (`setup_helix_cv_run.sh`)
- Required in the source: top, gro, ndx, `<prefix>.gro`, `<prefix>.cpt`, `plumed_variant.txt`, `mdp/` (+ fe_report.py).
- The script refuses an existing destination and records the sbatch line in `replica_info.txt`. Seed = `REP*100000+1`.
- The run uses `PREPROD=0 START=<prefix> MAXH=8000` (mirfakts). mode 1d forces FIRST2 = LAST2 = 0.

### D10. SLURM wrapper and staging (`run_opes_gmx.slurm`)
- Submission record. `MODULES_EXTRA`, then the gromacs module. Prepend `EXTRA_LD_DIRS` (only directories that exist) and print an `ldd` "not found" check.
  `GMX_MAXBACKUP=-1`.
- Results dir: `RESULTS_DIR`, else `RESULTS_TO=home` (submit dir), else `data` (`$DATA/<submit dir relative to $HOME>`; a dir outside $HOME uses its basename).
  Archive: `same` (`<results>/<jobid>`), `home`, `data` or `none`.
- Space test: `dd` NEED_MB (1000) MB into the results dir. On failure exit 1 with quota advice.
- Copy in: `alox5.top alox5.gro alox5.ndx run_opes_gmx.sh make_plumed.py fe_report.py mdp`, then restore from the results dir with the whitelist (rsync `-a --update`).
- Whitelist: `*.gro *.cpt *.edr *.xtc *.log prod.tpr *.dat *.data COLVAR molinfo_helix.pdb plumed_variant.txt .prod_done ptest/***`.
  Excluded: `alox5.* alox5_dry.* ptest/*.tpr ptest/*.xtc`. Inputs are never overwritten from results.
- Background sync every 1800 s. A USR1 trap (sent 900 s before the end) runs sync + archive. The wrapper waits in a loop because the trap interrupts `wait`.
  At the end: final sync and archive. Then `AUTO_RESUBMIT=1` with rc 3 → `sbatch` again from the submit dir. The job succeeds when rc ∈ {0, 3}.
- Archive: with a per-job scratch dir (basename == job id) copy everything. With a shared scratch, copy only files newer than `.job_start_<jobid>`.

## E. Helpers to port (see CLAUDE.md §8)
- `fe_report.py`: distances (Å, minimum image with triclinic gro box) from the first atom of residue `FE1` to six
  (resname, atom) partners, reading only the first 11000 gro rows (⚠ speed hack; port: solute atoms).
- `amber2gmx.py`:
  - ff19SB CMAP fix: backbone atoms in CMAPs get atom types suffixed with their residue's CMAP class, so GROMACS keeps 14 maps.
  - Position restraints: `fc_gmx = 2·fc·4.184·100` (5 kcal/mol/Å² → 4184 kJ/mol/nm²), written inline under `#ifdef POSRES`
    (solute heavy atoms) and `#ifdef POSRES_CA` (protein CA before the first metal + heavy atoms of the FE1/WT1/CA residues).
  - The ndx file holds `System` and `Solute`.
  - ⚠ There is no Amber 05_Back counterpart in the GROMACS chain.
- `check_topology.py`: compares bonded and 1-4 terms of the .top with a sander single point (JSON, kcal/mol). EEL14 is
  rescaled by the Coulomb-constant ratio. PASS if |diff| < max(0.05, 2e-4·|E|).
- `analyse_colvar.py`: weights `exp((opes.bias − opes.rct)/kT)`, kT in kJ/mol, Kish ESS, round trips between lo/hi, half-vs-half FES.
  ⚠ `--cv2` appears in the usage line but is not implemented.
- `blk.sh`: ⚠ assumes the 1D COLVAR layout (columns 6–9 = rct, zed, neff, nker); thresholds 7/8/12/13 are hard-coded.
- `extract_cv_frames.sh`: frames at multiples of the xtc stride, excluding the last 2 strides, at least 3000 ps apart, `nper` per target ± tol,
  plus the max-CV frame. `convert-tpr` to Solute, then `trjconv -pbc mol -center -ur compact` (centre on Protein, output System).
- `gamd_reweight.py`: keep the maths, CLI and output formats.
