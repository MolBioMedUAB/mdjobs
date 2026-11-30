# MD pipeline for Amber (cytosol and membrane): equilibration -> stabilization check -> GaMD

One configurable script set. No model file, system name or path is stored in any script; you set them in the CONFIG block of `run_MD.slurm`
(or export the same variables before `bash run_MD.sh`).

## Quick start
1. Copy this folder to the cluster. Open `run_MD.slurm` and fill the CONFIG block: `SYSTEM` (membrane | solution), `MODEL_PRMTOP`, `MODEL_INPCRD`,
   `PROT_RES`, `HET_RES` (+ partition, time, `AMBER_MODULE`).  `python3 scripts/topo_info.py <parm7>` shows the residue layout and
   `... --check <PROT_RES> <HET_RES>` prints the residues at the edges of your ranges (the driver prints the same check at every start).
2. Dry run (a few steps of every stage with the real engines, in `rep<N>/dryrun`): `DRY_RUN=1 sbatch --array=1 --time=00:30:00 run_MD.slurm`
3. Real run: `sbatch --array=1-3 run_MD.slurm` (3 INDEPENDENT chains, own directories and seeds) and, if the wall time is shorter than the run, `bash submit_chain.sh 12`.
A different system or starting point = a different CONFIG block (or a copy of `run_MD.slurm`); the run directory refuses a changed configuration.

## What runs
| part | what | engine |
|---|---|---|
| setup stages | every template of `templates/<SYSTEM>/` with a prefix below `PROD_PREFIX` (07), in name order. Engine, restraint reference, NPT and chunking are read from the rendered input (first stage on the CPU; `ntr=1` -> `-ref` = the stage's start coordinates; stage names ending in `CHUNKED_STAGES` run as short chunks) | pmemd / pmemd.cuda |
| 07 stage | unrestrained NPT, 2 fs, `PROD_NS` (250) in `SEG_NS` (25 ns) segments | pmemd.cuda |
| stabilization check | automatic, see below | python3 (stdlib) |
| GaMD equilibration | cMD statistics + boost equilibration in ONE run (`irest_gamd=0`), 2 fs, same topology | pmemd.cuda |
| GaMD production | `GAMD_PROD_NS` in segments (`irest_gamd=1`), `gamd-restart.dat` frozen and restored before every segment | pmemd.cuda |

Membrane and solution differ only where the system types differ: minimisation restraints, heating length, `04_Heat2` vs chunked `04_Density`, semi-isotropic vs isotropic coupling.
Both use the Berendsen barostat by default (`BAROSTAT=mc` is refused with GaMD). The GaMD inputs are derived from the rendered 07 input, so thermostat, barostat, cutoff and output settings are identical.
Number 08 is intentionally unused (no 4 fs/HMR stage).
**GaMD ensemble:** `GAMD_ENSEMBLE=nvt` (default) runs 09/10 at constant volume (`ntb=1`, `ntp=0`, the box of the end of the 07 stage); `npt` keeps the 07 coupling. The default was set to NVT after a first real run in which the GaMD equilibration (NPT, Berendsen, `ntp=1`) blew the box up to about 2.6e3 A; the cause was not established (the GaMD authors say NPT is generally preferred, and use NVT in their tutorial runs).

## Per-stage sanity check and watchdog
Every MD stage is checked at its end: output fields overflowed to `****` fail the stage (not marked done, restart renamed `.rst7.FAILED`); for the 07 and GaMD stages the density of every output block must stay in `DENSITY_MIN`-`DENSITY_MAX` (0.90-1.20 g/cc). While a stage runs, its `.out` is checked every `WATCH_SEC` (120 s) and the engine is stopped at the first overflow. The `average density` that pmemd prints in the `A V E R A G E S` block does not reveal a blow-up and is no longer used. `DRY_RUN` cannot detect this kind of problem. `SANITY=off` disables the checks.

## Stabilization check (automatic)
After the 07 stage the driver runs `scripts/check_equil.py` on the last `GATE_WINDOW_NS` (75 ns): block means of EPtot, VOLUME, Density, TEMP -> slope -> drift across the window.
An observable passes if its drift is not statistically significant (t-test on the block means) or is practically small (EPtot 0.05 %, VOLUME/Density 0.1 %, TEMP 0.5 K); the mean TEMP must be within 1 K of `TEMP`.
* PASS: the GaMD part starts in the same job (or the next job of the chain).
* FAIL or not evaluable: exit code 3, `07_Prod.equil_check.txt` holds the table, GaMD is NOT started. Then: `PROD_NS=<longer>` (continues from the last segment), or `GATE_EXTEND_NS=<ns>` to extend automatically in whole segments, or `GATE=off`.
It tests system-level stabilization only. It does not test protein conformation, membrane thickness or area per lipid.
Calibration on a real 600 ns membrane run (100 ns at 2 fs + 500 ns at 4 fs): windows ending at 75 ns FAIL (EPtot drift 0.13 %), at 90 and 100 ns PASS, all later windows PASS.
Note from that data: EPtot steps up by about 8.8e3 kcal/mol (about 1.5 %) at the 2 fs -> 4 fs/HMR switch and does not relax; dt, HMR and gamma_ln changed together, so the cause was not isolated.
That is a reason not to compare absolute potential energies of cMD at 4 fs with GaMD at 2 fs.

## GaMD defaults (agent choices, not confirmed): see `gamd_inputs.py`
ntave = 4 x NATOM rounded up to 10000; ntcmd = nteb = 10 x ntave; ntcmdprep = ntebprep = 2 x ntave; dual boost (igamd=3), iE=1, sigma0P = sigma0D = 6.0 kcal/mol.
Reweight only the production logs `10_GaMD_Prod_*.gamd.log`: `analysis/gamd_reweight.py` (usage in its header).

## Not tested
`tests/run_tests.sh` (mock engine, 12 scenarios: both systems, gate fail and extension, resume, changed configuration, dry run, bad input, engine failure, box blow-up, NVT/NPT inputs, watchdog) passes: `bash tests/run_tests.sh . <folder with m.parm7 m.rst7 s.parm7 s.rst7> <workdir>` (real topologies for the residue layout, dummy coordinates). It tests the driver logic only, not pmemd.
Real pmemd / pmemd.cuda (all GaMD keys, GaMD with the semi-isotropic coupling of the membrane inputs, the gamd.log column layout), SLURM scripts. Run the dry run first.
