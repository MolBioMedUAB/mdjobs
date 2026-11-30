# MD package (alox5_sol): protein in a water box, pmemd / pmemd.cuda
System: 147081 atoms, oct box [117.407, 117.407, 117.407] A, angles [109.471, 109.471, 109.471], 34000 waters, K+ 104 / Cl- 92 (ion numbers: 'add', 0.15 M), net charge -0.1586; protein residues 1-673, hetero residues 674-677, solute = residues 1-677.
Starting box: density 0.925 g/cc, closest solute-to-own-image distance 40.12 A (the box contracts by a few % in 04_Density).
Force field: {'protein': 'ff19SB', 'water': 'opc', 'ions': 'auto', 'gaff': 'gaff'}. Temperature 310.0 K, cutoff 10.0 A, isotropic pressure coupling, hydrogen-mass-repartitioned topology alox5_sol_hmr.parm7 for the 4 fs run; alox5_sol_dry.parm7 = solute only (for stripped trajectories).
Run (needs pmemd, pmemd.cuda; cpptraj for the stored PDBs): `REP=1 bash run_MD.sh` inside a replica folder, or edit run_MD.slurm and `bash submit_chain.sh 8` (3 replicas).
| stage | engine | what | restraints (5 kcal/mol/A2) |
|---|---|---|---|
| 01_Min | pmemd (CPU) | 2000 steps | solute heavy atoms (:1-677 & !@H=) |
| 02_Min2 | pmemd.cuda | 10000 steps | none |
| 03_Heat | pmemd.cuda | NVT 0->310.0 K, 100 ps (80 ps ramp + 20 ps hold) | all solute atoms (:1-677) |
| 04_Density_001.. | pmemd.cuda | NPT, Berendsen, 5 x 20 ps chunks (DENS_CHUNKS) | all solute atoms |
| 05_Back | pmemd.cuda | NPT 1 ns, Berendsen | :674-677 | :1-673@CA,C,N |
| 06_Calpha | pmemd.cuda | NPT 1 ns, Berendsen | :674-677 | :1-673@CA |
| 07_Prod | pmemd.cuda | NPT 100 ns, 2 fs, Monte Carlo barostat, unrestrained equilibration | none |
| 08_Long | pmemd.cuda | NPT 500 ns, 4 fs, HMR, Monte Carlo barostat | none |
The restraint reference of every restrained stage is the structure that stage starts from.
Box-change stop: a tleap water box starts below the equilibrium density. If pmemd.cuda stops in 04-06 with "Periodic box dimensions have changed too much", run_MD.sh restarts that stage
from its last restart file (up to MAX_BOX_RESTARTS=5 times; pmemd.cuda's own advice). Fallback: `CPU_STAGES="04_Density" PMEMD_CPU="mpirun -np 16 $AMBERHOME/bin/pmemd.MPI" bash run_MD.sh`.
run_MD.sh stores the final coordinates of every stage (01_Min included) in coords/NAME.rst7 and coords/NAME.pdb (SAVE_COORDS=0 to disable, PDB_MASK=':1-677' for solute only).
Analysis (inside a replica folder): cpptraj -p ../alox5_sol.parm7 -i ../analysis/image.trajin, then prot_rmsd.trajin / strip_solvent.trajin / site_check.trajin; solution_check.trajin reads the raw trajectories.
Check before trusting the run: the average density printed by run_MD.sh for 05/06 (about 1.0 g/cc), and min_image.dat (the solute must not approach its periodic image).
Not tested without a GPU: pmemd.cuda behaviour (including the automatic box-change restart on a real GPU), SLURM scripts, real trajectories.
