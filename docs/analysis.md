# Analysis and conversion

Install the extras you need: `pip install -e '.[analysis]'` (numpy, matplotlib), `pip install -e '.[convert]'`.

## Options common to `mdjobs analyse`

| option | effect |
|---|---|
| `--nice` | run at niceness 19 with one OpenMP thread (or the machine's `analysis.omp_threads`) |
| `--detach` | run in the background; output goes to `mdjobs-<command>-<time>.log` in the current folder |
| `--foreground` | do not detach even if the machine entry says so |

The machine's `analysis:` settings apply automatically.

## `analyse gamd`

```bash
mdjobs analyse gamd reweight-prep --logs rep1/10_GaMD_Prod_*.gamd.log --temp 310 --out w.dat
mdjobs analyse gamd reweight-pmf --weights w.dat --cv rg.dat --cvcol 2 --temp 310 --out rep1_rg
```

`reweight-prep` reads `gamd.log` files and writes `dV/kT | step | dV` (kcal/mol), with dV = column 7 + column 8
(`--cols` changes this; `--skip N` drops the first N frames). It prints the standard deviation of dV and the effective sample
size. Use production logs only.

`reweight-pmf` needs **one CV row per weight row**: compute the CV from the same trajectories, in the same order.

| option | default |
|---|---|
| `--weights`, `--cv`, `--temp` | required |
| `--cvcol` | 2 |
| `--cv2`, `--cvcol2` | 2D surface |
| `--method` | `cumulant` (2nd order); also `exp`, `none` |
| `--bins`, `--cutoff`, `--emax` | 50, 10 frames per bin, 12 kcal/mol |
| `--blocks` | 4 (spread between blocks) |
| `--range`, `--range2`, `--label`, `--label2`, `--out` | `--out pmf` |

Writes `<out>_pmf.dat` and, with matplotlib, `<out>_pmf.png`.

## `analyse opes`

```bash
mdjobs analyse opes colvar COLVAR --barrier 100 --cv helix.lessthan --lo 7 --hi 13
mdjobs analyse opes blocks COLVAR 10
mdjobs analyse opes frames <jobdir> --targets "3 7 10 13 15"
```

**`colvar`** (needs numpy): block means, transitions between `--lo` (7) and `--hi` (13), the Kish effective sample size of the
weights, and the reweighted free-energy profile of each half of the run as a convergence check. `--barrier` is required (the
OPES barrier in kJ/mol); other options: `--cv` (default: second column), `--cv2` and `--bins2` (2D surface), `--temperature`
(310), `--block-ns` (10), `--bins` (`0:16:0.5`), `--skip-ns`.

Weights are `exp((opes.bias − opes.rct)/kT)`; wall and restraint bias columns are added. A `COLVAR` with a moving restraint is
refused, and one without `opes.bias` (metadynamics only) cannot be analysed here. If the two halves disagree or the effective
sample size is a few per cent, do not quote the profile.

**`blocks`**: one line per time block (default 10 ns): mean and maximum of the CV, the fraction below `--below` (8) and above
`--above` (12), `rct`, `zed`, `neff`, `nker`, and crossings between `--lo` and `--hi`. The default thresholds suit the helicity
CV.

**`frames`**: writes PDB structures of the solute at chosen CV values into `<jobdir>/frames_cv/`. It uses the second column of
`COLVAR`, `prod.xtc` and `prod.tpr`. For each target it takes up to `--nper` (2) frames within `--tol` (0.3), at least
`--min-sep-ps` (3000) apart, on the trajectory interval (`--stride-ps`, default `prod.save_ps`), ignoring the last two intervals;
plus the frame with the largest CV. It runs `gmx` from `machines.yaml`.

## `analyse cpptraj`

```bash
mdjobs analyse cpptraj image <jobdir>
mdjobs analyse cpptraj prot_rmsd <jobdir>
mdjobs analyse cpptraj site_check <jobdir> --site fe_asn=:554@OD1,:674@FE
```

Runs a preset inside an Amber job directory. Masks come from the job (`protein_residues`, `nsolute`).

| preset | needs | writes |
|---|---|---|
| `image` | trajectories | `image.nc` (autoimaged) |
| `prot_rmsd` | `image.nc` | `prot_rmsd.dat` (CA) |
| `site_check` | `image.nc`, at least one `--site NAME=MASK,MASK` | `site_distances.dat` |
| `solution_check` | trajectories (every 10th frame) | `box.dat`, `volume.dat`, `radgyr.dat`, `min_image.dat` |
| `strip_solvent` | `image.nc` | `dry.nc` |

Trajectories default to `07_Prod_*.nc` and `08_Long_*.nc`; for GaMD give `--traj '10_GaMD_Prod_*.nc'`. The reference is
`02_Min2.rst7` (`--reference`). `--print` shows the cpptraj input without running; existing outputs need `--force`. Inputs and
logs are kept in `<jobdir>/analysis/`.

## `convert amber2gmx`

```bash
mdjobs convert amber2gmx --prmtop sys_hmr.parm7 --rst7 sys.rst7 --prefix sys
```

Writes `sys.top`, `sys.gro` and `sys.ndx` (groups `System`, `Solute`) with ParmEd. It also:

- gives CMAP atoms residue-specific atom types, so that ff19SB's maps are not merged;
- writes position restraints behind `#ifdef POSRES` (solute heavy atoms) and `#ifdef POSRES_CA` (protein CA and metal site),
  converting `--fc` (5 kcal/mol/Å²) to GROMACS units. `--no-posres` omits them.

Residue names: `--metal-residues` (`FE1,WT1,CA`), `--water-residues` (`WAT,HOH`), `--ion-residues` (`K+,Cl-,Na+`). Existing
outputs need `--force`.

For `opes` production at 4 fs, convert the hydrogen-mass-repartitioned topology.

## `convert check-topology`

```bash
mdjobs convert check-topology sys_dry.top sys_dry.gro sander_terms.json sys_dry.rst7
```

Recomputes bond, angle, dihedral, CMAP and 1-4 energies from the GROMACS topology of the dry solute and compares them with a
sander single point given as JSON (`BOND`, `ANGLE`, `DIHED`, `VDW14`, `EEL14`, `CMAP`, kcal/mol). Needs numpy and scipy.
**Read the last line** (`OVERALL PASS` or `CHECK`): the command exits successfully in both cases.

The conversion commands have been tested with stand-ins for ParmEd and scipy only. Compare one real system before relying on
them.
