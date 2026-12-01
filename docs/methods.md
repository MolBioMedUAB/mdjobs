# Methods

| method | engine | stages |
|---|---|---|
| `cmd` | Amber | equilibration 01–06, production 07, stabilization gate, 08_Long (4 fs, HMR) |
| `gamd` | Amber | equilibration 01–06, 07, gate, GaMD equilibration 09, GaMD production 10 |
| `opes` | GROMACS + PLUMED | minimisation and equilibration, optional unbiased run, biased production |

All keys and defaults: [yaml_reference](yaml_reference.md). Where each default comes from (and which are still unconfirmed
proposals): the `METHOD.md` file of each method. Differences from the old script pipelines: [DEVIATIONS](DEVIATIONS.md).

## Amber methods (`cmd`, `gamd`)

### System

| key | meaning |
|---|---|
| `system.type` | `solution` or `membrane`: selects the input templates |
| `system.prmtop`, `system.inpcrd` | topology and start coordinates |
| `system.protein_residues` | range `first-last`; used for the backbone and CA restraint masks |
| `system.het_residues` | range restrained together with the protein, or `none` |
| `system.nsolute` | last solute residue. `auto`: the residue before the first water or monovalent ion; the solvent must be contiguous at the end |

`validate` prints the first and last residue of each range so you can confirm them, and refuses ranges outside the solute.

### Stages

Run lengths below follow from the templates (2 fs up to 07). All dynamics use a Langevin thermostat and SHAKE; the temperature
is `md.temp_k` (310 K) and the cut-off `md.cut_a` (10 Å).

| solution | membrane | content |
|---|---|---|
| `01_Min` (CPU) | `01_Min` (CPU) | minimisation; solution: 2000 steps with solute heavy atoms restrained; membrane: 1000 steps, unrestrained |
| `02_Min2` | `02_Min2` | unrestrained minimisation, 10000 steps |
| `03_Heat` | `03_Heat` | solution: 100 ps NVT heating to the target; membrane: 5 ps NVT to 100 K. Solute restrained |
| `04_Density_NNN` | `04_Heat2` | solution: NPT, 5 chunks of 20 ps; membrane: 100 ps NPT heating from 100 K. Solute restrained |
| `05_Back` | `05_Back` | 1 ns NPT, backbone (and het residues) restrained |
| `06_Calpha` | `06_Calpha` | 1 ns NPT, CA (and het residues) restrained |
| `07_Prod_NNN` | `07_Prod_NNN` | unrestrained NPT, `md.prod_ns` (250) in segments of `md.seg_ns` (25) |
| `07_gate` | `07_gate` | stabilization check |

Restraint weight is 5 kcal/mol/Å². Membrane systems use semi-isotropic pressure coupling with zero surface tension.

Settings that act on stages: `md.cpu_stages` (stage-name prefixes to run on the CPU), `md.dens_chunks` and
`md.chunked_stages` (which stages are split, default those ending in `_Density`), `md.traj_ps` (trajectory interval of
07, 08 and GaMD), `md.save_coords` and `md.pdb_mask` (a restart copy and PDB of each stage in `coords/`).

**Seeds.** Inputs with `ig=-1` get `ig = replica*100000 + offset + ordinal`, where the ordinal counts the runs of the job and
the offset is 9000 for GaMD stages.

**Files per run.** `NAME.mdin` (the input actually used), `NAME.out`, `NAME.rst7`, `NAME.nc` (dynamics), `NAME.mdinfo`,
`NAME.log`, and `NAME.done` when it passed the checks.

### Safety checks

- While a dynamics stage runs, every `sanity.watch_s` seconds (120) a watchdog looks for overflowed fields (`****`) in the
  `.out` file and stops the engine.
- After each stage the run fails on: a non-zero engine exit, a missing or leftover restart, `NaN` or `vlimit exceeded`.
- For dynamics, if `sanity.enabled`: any `****` fails the stage; in 07, 08 and GaMD the density must also stay within
  `sanity.density_min`–`density_max` (0.9–1.2 g/cm³). The restart of a failed stage is renamed `NAME.rst7.FAILED`.
- In 01–06, a GPU stop for a changed periodic box is restarted automatically (NPT stages, up to `md.max_box_restarts`).

### Stabilization gate

After 07, the last `gate.window_ns` (75) of the finished segments are split into `gate.blocks` (6) blocks. For temperature,
potential energy, volume and density, a line is fitted to the block means. An observable passes if its drift over the window is
not statistically significant (95 %), or is small: 0.5 K for temperature, 0.05 % for energy, 0.1 % for volume and density. The
mean temperature must also be within 1 K of the target.

- **Pass:** later stages start. Report: `07_Prod.equil_check.txt`.
- **Fail:** if the extra length stays within `gate.extend_ns` (0), one more 07 segment is added and the gate runs again;
  otherwise exit 3. An unreadable `.out` file counts as a fail.
- **Not enough data:** exit 3.
- `gate.enabled: false` skips it.

It looks at system-level observables only, not at the structure of the protein.

### Identity (Amber)

System type; paths and checksums of `prmtop` and `inpcrd`; protein and het ranges; `nsolute`; temperature; cut-off; barostat;
`traj_ps`; `seg_ns`; `dens_chunks`; `chunked_stages`.

## `cmd`

Adds the block `long:` to the common Amber keys.

| key | default | meaning |
|---|---|---|
| `long.enabled` | true | run `08_Long` after the gate |
| `long.prmtop_hmr` | none | hydrogen-mass-repartitioned topology; **required** when enabled |
| `long.ns` | 500 | length, in segments of `md.seg_ns` |

`08_Long_NNN` uses a 4 fs time step and continues from the last 07 restart.

- The HMR topology must have the same atoms and residues as `prmtop`; a warning appears if no hydrogen looks repartitioned.
- Its checksum is recorded when 08 starts (`08_Long.hmr.sha256`); a different file is refused afterwards.
- Once an 08 segment has finished, 07 cannot be extended: extend `long.ns`.
- The membrane `08_Long.in` has never run on a real engine (`validate` warns).
- `md.barostat: mc` is allowed with a warning.

## `gamd`

Adds the block `gamd:`.

| key | default | meaning |
|---|---|---|
| `gamd.mode` | `dual` | boost: `dual` (igamd=3), `tot` (1), `dih` (2), `nb` (4), `dualnb` (5) |
| `gamd.prod_ns` | 500 | production length |
| `gamd.sigma0p`, `gamd.sigma0d` | 6.0 | σ0 of the two boosts, kcal/mol |
| `gamd.ie` | 1 | threshold energy option `iE` |
| `gamd.cmd_aves`, `eb_aves`, `prep_aves` | 10, 10, 2 | lengths in units of `ntave`; `prep_aves` must be the smallest |
| `gamd.ensemble` | `nvt` | `nvt` or `npt` |
| `gamd.start` | last 07 restart | start restart file of the GaMD equilibration |

The inputs `09_GaMD_Equil.in` and `10_GaMD_Prod.in` are written at build time from `07_Prod.in`:

- `ntave` = 4 × number of atoms, rounded up to a multiple of 10000;
- equilibration: `ntcmd` = `cmd_aves` × `ntave`, `nteb` = `eb_aves` × `ntave`;
- production segments are the largest multiple of `ntave` that fits in `md.seg_ns` (at least one), and the total is rounded up
  to a multiple of `ntave`, so it can be slightly longer than `gamd.prod_ns`;
- `ntave` must be the same in both inputs.

The equilibration writes the boost parameters; they are kept as `09_GaMD_Equil.gamd-restart.dat` and restored before every
production segment. Each segment's boost log is `NAME.gamd.log`. **Reweight only the production logs**
(`10_GaMD_Prod_*.gamd.log`).

`md.barostat: mc` is refused. After the GaMD equilibration is done, changing `mode`, `sigma0p`, `sigma0d`, `ie`, `cmd_aves`,
`eb_aves`, `prep_aves` or `ensemble` in the same directory is refused.

## `opes`

### Input files

| key | meaning |
|---|---|
| `system.type` | `solution` (default) or `membrane`: membrane uses semi-isotropic pressure coupling in density, calpha and equil (DEVIATIONS 68) |
| `system.top` | self-contained topology (no `#include` of files next to it) |
| `system.gro` | start structure |
| `system.ndx` | index file with at least the groups `System` and `Solute` |
| `system.protein_atoms` | number of protein atoms, or `auto`: the atoms before the first residue named `system.protein_end_resname` (default `FE1`) |

For a system without `FE1`, set `protein_atoms` or `protein_end_resname`. Inputs must lie outside the job directory.

### Stages

`start.mode: full`:

| stage | content |
|---|---|
| `em1`, `em2` | steepest descent, 3000 steps with restraints, then 10000 without |
| `heat` | 100 ps, 10 K to target, random velocities (`gen-seed = -1`), solute heavy atoms restrained |
| `density` | 500 ps NPT, solute heavy atoms restrained |
| `calpha` | 1 ns NPT, CA and metal site restrained |
| `equil` | 5 ns NPT, unrestrained |
| `unbiased` | 50 ns NVT with PLUMED only monitoring the CVs (skipped when `stages.unbiased_ns: 0`) |
| `prod` | biased NVT production, `prod.ns` (200) |

Preparation up to `calpha` uses 2 fs; `equil`, `unbiased` and `prod` use 4 fs. So the topology must be built for 4 fs.
Restraints use the macros `POSRES` and `POSRES_CA` in the topology. The thermostat is the `sd` integrator; pressure coupling is
C-rescale, isotropic. Lengths are set under `stages:`.

Around the PLUMED stages there are small ones: `grompp_<name>`, `plumed_variant` and `plumed_<name>` (writes `plumed.dat`).

`start.mode: from_state` skips the preparation. It copies `<prefix>.gro`, `<prefix>.cpt` and `plumed_variant.txt` from
`start.from_dir` (default prefix `unbiased`; `prod` is not allowed) and goes straight to production. `start.mdp_from: source`
takes the production `.mdp` from that directory (`mdp/prod.mdp`, else `inputs/prod.mdp`) with the new lengths; `package` uses the
built-in one.

**Seed.** `prod.seed: auto` writes `ld-seed = replica*100000 + 1`; `-1` keeps it random.

**grompp warnings.** `mdjobs` runs `grompp` with a high `-maxwarn` and then counts the warnings itself. It accepts
`engine.maxwarn` (0) plus the warnings named in `system.allowed_grompp_warnings` (default `net_charge`). Otherwise the stage
fails and the `.tpr` is renamed `.tpr.rejected`.

**PLUMED variant probe.** Because the hydrogen naming expected by PLUMED differs between builds, a 2-step CPU run in `ptest/`
tries the variants of `ALPHARMSD` until one writes a `COLVAR`. The choice is stored in `plumed_variant.txt`.

### Restarting, wall time, extension

- `unbiased` and `prod` run with `-maxh`: `prod.maxh`, else the machine's `maxh`, else 23.3 h, minus the time already used.
  When GROMACS reports "Run time exceeded" the job ends with exit 4. The next job resumes from the checkpoint and appends.
- Production resumes when `prod.cpt`, the bias state (`State.data` for OPES, `HILLS` for metadynamics) and
  `plumed_variant.txt` are all there. Otherwise it starts from the beginning, and earlier production files are moved to
  `.replaced/prod-N/`.
- Raising `prod.ns` extends the run with `gmx convert-tpr -extend`; the previous `.tpr` and `.gro` are kept as `*.prevN`.
  Lowering it has no effect (a warning is printed).
- Preparation stages are not wall-time aware: an interrupted one is repeated or continued from its own checkpoint.

### Defining the bias: `opes:` or `plumed:`

Give one of the two. With neither, `opes:` with its defaults is used.

#### `opes:` (helicity preset)

OPES-explore on the PLUMED `ALPHARMSD` helix content of one residue range, or two for a 2D bias.

| key | default | meaning |
|---|---|---|
| `cv1.residues` | `172-198` | biased range (at least 6 residues) |
| `cv2.residues` | none | second biased range |
| `barrier_kj` | 100 | OPES `BARRIER` |
| `pace`, `sigma_min` | 500, 0.1 | kernel stride; minimum width (the width is adaptive) |
| `r0_nm` | 0.08 | `ALPHARMSD` `R_0` |
| `ee_residues` | `172-198` | range for the end-to-end distance and radius of gyration (monitored) |
| `monitor_ranges` | none | more helix ranges to print, not biased |
| `monitor_windows` | none | prints every 6-residue window inside the range to `windows.dat` |
| `colvar_stride`, `state_stride` | 500, 5000 | output strides in steps |

**The default ranges are those of ALOX5.** Set `cv1.residues` and `ee_residues` for any other protein.

`COLVAR` columns: time, the biased CVs, the monitored ranges, `ee`, `rg`, `opes.bias`, `opes.rct`, `opes.zed`, `opes.neff`,
`opes.nker`.

#### `plumed:` (general block)

```yaml
plumed:
  cvs:
    - {name: d, type: distance, a: {residue: 12, atoms: CA}, b: {group: Ligand}}
    - {name: helix, type: alpharmsd, residues: 172-198}
  bias:
    opes: {type: opes_metad, args: [d], barrier_kj: 40, pace: 500}
    walls:
      - {type: upper, arg: d, at: 3.0, kappa: 200}
  print: {stride: 500}
```

CV types:

| `type` | keys |
|---|---|
| `distance` | `a`, `b` (an atom selection or a list; several atoms mean their centre of mass) |
| `coordination` | `a`, `b`, `r0_nm`, optional `nn`, `mm` |
| `torsion` | `atoms`: exactly four selections, one atom each |
| `gyration` | `atoms` |
| `rmsd` | `reference` (file), `rmsd_type` (`OPTIMAL` or `SIMPLE`) |
| `alpharmsd` | `residues` (at least 6), `r0_nm` (0.08) |

An atom selection has exactly one of `group` (from the `.ndx`), `residue` (number), `residues` (range) or `resname`; the last
three can be narrowed with `atoms: [names]`. A residue number that occurs more than once in the `.gro` is refused: use a group.
`validate` prints the atoms each selection resolved to.

CV names use letters, digits and `_`, and may not be `opes`, `metad`, `time`, `wallN`, `restraintN` or `movingN`.

Bias (needs at least one of `opes`, `metad`, `moving`; `opes` and `metad` exclude each other):

| key | contents |
|---|---|
| `opes` | `type` (`opes_explore`, `opes_metad`), `args`, `barrier_kj`, `pace`, optional `sigma` or `sigma_min` (one per CV), `state_stride` (5000) |
| `metad` | well-tempered: `args`, `sigma`, `height_kj`, `pace`, `biasfactor` |
| `walls` | `type` (`upper`, `lower`), `arg`, `at`, `kappa`, optional `exp` |
| `restraints` | `arg`, `at`, `kappa` |
| `moving` | `arg`, `schedule`: at least two `{step, at, kappa}` with increasing `step` |

Barrier, pace, widths, heights and force constants have no defaults. The unbiased stage writes the CVs to
`unbiased_colvar.dat` without any bias.

### Site report

Optional. After each finished stage, logs the distances (Å) from a central atom to listed partners:

```yaml
site_report:
  centre: {resname: FE1}                      # first atom of that residue
  partners: [[HD1, NE2], [WT1, OW]]           # [residue name, atom name]
```

### Identity (`opes`)

Checksums of `top`, `gro`, `ndx`, the `from_state` start files and any RMSD reference; protein atom count; temperature; start
mode. With `opes:`: both CV ranges, `r0_nm`, `barrier_kj`, `ee_residues`, `monitor_ranges`, `monitor_windows`. With `plumed:`:
the CVs and bias, except `print`, the OPES `pace`, `sigma_min`, `state_stride` and the metadynamics `pace`.

### Engine settings

| key | default | meaning |
|---|---|---|
| `engine.plumed_num_threads` | 1 | `PLUMED_NUM_THREADS` of the PLUMED runs |
| `engine.gpu_flags` | `-nb gpu -pme gpu` | added to `mdrun` (not to minimisation) |
| `engine.maxwarn` | 0 | extra `grompp` warnings accepted |
