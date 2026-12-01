"""Amber (prmtop + rst7) -> GROMACS (top, gro, ndx): opes_pipeline/helpers/amber2gmx.py, with the metal-site, water and ion
residue names as options (legacy values by default). `mdjobs convert amber2gmx`. Needs ParmEd (AmberTools)."""

from __future__ import annotations

import argparse
import copy
import os
import re

LEGACY_DOC = """
Amber (prmtop + rst7) -> GROMACS (top, gro, index.ndx) for the ALOX5 solution build
(ff19SB + OPC + MCPB Fe site), with the two ParmEd problems for this system fixed:

 1. ff19SB CMAP: Amber keeps 14 residue-specific CMAP maps, but GROMACS (and ParmEd's writer) look a CMAP up by
    the five ATOM TYPES, so all 667 instances collapsed onto ONE map. Fix: every backbone atom that takes part in a CMAP
    gets an extra atom type suffix = the CMAP class of its own residue (LJ parameters copied unchanged; all other
    bonded parameters are written per instance by ParmEd, so the new types change nothing else).
 2. Position restraints for the equilibration (E = k d^2 as in Amber, k = 5 kcal/mol/A^2 -> GROMACS fc = 2*5*418.4 = 4184
    kJ/mol/nm^2) are written inline behind #ifdef POSRES (all solute heavy atoms) and #ifdef POSRES_CA (protein CA + Fe/WT1/Ca2+).

Run where ParmEd exists (AmberTools): python amber2gmx.py --prmtop alox5_sol_hmr.parm7 --rst7 alox5_sol.rst7 --prefix alox5
"""


def parser(prog: str) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog, description=LEGACY_DOC, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--prmtop", required=True)
    ap.add_argument("--rst7", required=True)
    ap.add_argument("--prefix", default="alox5")
    ap.add_argument("--fc", type=float, default=5.0, help="Amber restraint weight, kcal/mol/A^2 (E = k d^2)")
    ap.add_argument("--no-posres", action="store_true", help="do not write posres blocks (dry/check system)")
    ap.add_argument("--metal-residues", default="FE1,WT1,CA", help="metal-site residues restrained with the CA atoms")
    ap.add_argument("--water-residues", default="WAT,HOH")
    ap.add_argument("--ion-residues", default="K+,Cl-,Na+")
    ap.add_argument("--force", action="store_true", help="overwrite existing PREFIX.top/.gro/.ndx")
    return ap


def main(argv: list[str] | None = None, prog: str = "amber2gmx.py") -> None:
    a = parser(prog).parse_args(argv)
    metal_names = tuple(x for x in a.metal_residues.split(",") if x)
    water_names = tuple(x for x in a.water_residues.split(",") if x)
    ion_names = tuple(x for x in a.ion_residues.split(",") if x)
    water_and_ions = ("WAT", "K+", "Cl-") + water_names + ion_names
    existing = [a.prefix + e for e in (".top", ".gro", ".ndx") if os.path.exists(a.prefix + e)]
    if existing and not a.force:
        raise SystemExit(f"not overwriting {', '.join(existing)}; choose another --prefix or use --force")
    try:
        import parmed as pmd
    except ImportError as e:
        raise SystemExit("amber2gmx needs ParmEd (AmberTools, or the mdjobs [convert] extra)") from e

    p = pmd.load_file(a.prmtop, a.rst7)
    n_atoms = len(p.atoms)

    # ---- 1. residue-specific CMAP -> distinct atom types
    cls = {}
    for c in p.cmaps:
        cls[c.atom3.residue.idx] = p.cmap_types.index(c.type)
    involved = set()
    for c in p.cmaps:
        for at in (c.atom1, c.atom2, c.atom3, c.atom4, c.atom5):
            involved.add(at.idx)
    cache = {}
    for i in sorted(involved):
        at = p.atoms[i]
        k = cls.get(at.residue.idx, "x")
        key = (at.type, k)
        if key not in cache:
            nt = copy.copy(at.atom_type)
            nt.name = f"{at.type}_{k}"
            cache[key] = nt
        at.atom_type = cache[key]
        at.type = cache[key].name
    print(f"{len(p.cmaps)} CMAP instances, {len(p.cmap_types)} residue-specific maps, {len(cache)} new atom types")

    # ---- write with ParmEd, then post-process
    top = a.prefix + ".top"
    gmx_top = pmd.gromacs.GromacsTopologyFile.from_structure(p)
    gmx_top.write(top)
    gro = a.prefix + ".gro"
    gmx_top.save(gro, overwrite=True)

    # solute = protein + MCPB residues + Fe/WT1/Ca2+ (everything up to the last Ca2+); K+/Cl-/water follow
    first_wat = min([r.idx for r in p.residues if r.name in water_names] + [len(p.residues)])
    metal_res = [r.idx for r in p.residues if r.idx < first_wat and r.name in metal_names]
    if metal_res:
        first_metal = min(metal_res)
        first_wat = max(metal_res) + 1  # first residue after the last Ca2+
    else:  # no metal site: the solute ends before the first water or ion
        print(f"[warn] no residue named {', '.join(metal_names)}: no metal restraints are written")
        first_wat = min([r.idx for r in p.residues if r.name in water_names or r.name in ion_names] + [len(p.residues)])
        first_metal = first_wat
    solute_atoms = sum(len(r.atoms) for r in p.residues if r.idx < first_wat)
    heavy = [x.idx + 1 for x in p.atoms if x.residue.idx < first_wat and x.atomic_number > 1]
    ca_metal = [
        x.idx + 1
        for x in p.atoms
        if (x.residue.idx < first_metal and x.name == "CA") or (x.residue.idx in metal_res and x.atomic_number > 1)
    ]

    # per-moleculetype local numbering: atoms of molecule m are numbered 1..n inside it
    txt = open(top).read()
    parts = re.split(r"(?m)^(?=\[ moleculetype \])", txt)
    head, mols = parts[0], parts[1:]
    mol_names, mol_sizes = [], []
    for m in mols:
        name = re.search(r"\[ moleculetype \]\n;[^\n]*\n(\S+)", m).group(1)
        ablock = re.search(r"\[ atoms \]\n(.*?)\n\n", m, re.S).group(1)
        n = sum(1 for l in ablock.splitlines() if l.strip() and not l.lstrip().startswith(";"))
        mol_names.append(name)
        mol_sizes.append(n)

    molecules = re.findall(r"(?m)^(\S+)\s+(\d+)\s*$", txt.split("[ molecules ]")[1])
    # global atom ranges of the solute molecules (only the first solute-sized moleculetypes matter for posre)
    offset = 0
    posre_blocks = {}
    if not a.no_posres:
        k_gmx = 2 * a.fc * 4.184 * 100
        glob_start = {}
        cur = 0
        for nm, cnt in molecules:
            cnt = int(cnt)
            idx = mol_names.index(nm)
            glob_start.setdefault(nm, cur)
            cur += cnt * mol_sizes[idx]
        for nm in mol_names:
            s, n = glob_start.get(nm, None), mol_sizes[mol_names.index(nm)]
            cnt = dict((x, int(y)) for x, y in molecules)[nm]
            if s is None or s >= solute_atoms or cnt != 1 and nm in water_and_ions:
                continue
            loc = lambda sel: [g - s for g in sel if s < g <= s + n]
            lines = []
            for macro, sel in (("POSRES", heavy), ("POSRES_CA", ca_metal)):
                L = loc(sel)
                if L:
                    lines.append(
                        f"#ifdef {macro}\n[ position_restraints ]\n; atom funct fcx fcy fcz\n"
                        + "".join(f"{i:6d}  1  {k_gmx:.1f} {k_gmx:.1f} {k_gmx:.1f}\n" for i in L)
                        + "#endif\n"
                    )
            posre_blocks[nm] = "\n" + "\n".join(lines) + "\n"
            print(f"posres written in moleculetype {nm}: heavy {len(loc(heavy))}, CA+metal {len(loc(ca_metal))}")
    # insert blocks at the end of each solute moleculetype (before the next [ moleculetype ] / [ system ])
    new_mols = []
    for nm, m in zip(mol_names, mols):
        if nm in posre_blocks:
            if "[ system ]" in m:
                body, tail = m.split("[ system ]", 1)
                m = body.rstrip("\n") + "\n" + posre_blocks[nm] + "[ system ]" + tail
            else:
                m = m.rstrip("\n") + "\n" + posre_blocks[nm]
        new_mols.append(m)
    open(top, "w").write(head + "".join(new_mols))

    # ---- index file
    n_tot = n_atoms
    with open(a.prefix + ".ndx", "w") as f:

        def grp(name, ids):
            f.write(f"[ {name} ]\n")
            for i in range(0, len(ids), 15):
                f.write(" ".join(f"{x:6d}" for x in ids[i : i + 15]) + "\n")

        grp("System", list(range(1, n_tot + 1)))  # grompp does not add default groups when an index file is given
        grp("Solute", list(range(1, solute_atoms + 1)))
    print(
        f"wrote {top}, {gro}, {a.prefix}.ndx | atoms {n_tot}, solute atoms {solute_atoms}, protein atoms "
        f"{sum(len(r.atoms) for r in p.residues if r.idx < first_metal)}"
    )


if __name__ == "__main__":
    main()
