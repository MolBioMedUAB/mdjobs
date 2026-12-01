"""Stand-in for ParmEd in the tests of amber2gmx: the "prmtop" is a JSON description, and only what the converter uses is
here (atoms, residues, CMAPs, and a GROMACS writer whose text has the shape ParmEd's has). It does not check ParmEd itself.

{"molecules": [[name, residues_per_copy, copies]], "residues": [[name, [[atom, type, atomic_number], ...]]],
 "cmaps": [[[five atom indices], type_index]], "cmap_types": n}"""

import json


class AtomType:
    def __init__(self, name):
        self.name = name


class Residue:
    def __init__(self, idx, name):
        self.idx, self.name, self.atoms = idx, name, []


class Atom:
    def __init__(self, idx, name, type_, number, residue):
        self.idx, self.name, self.type, self.atomic_number, self.residue = idx, name, type_, number, residue
        self.atom_type = AtomType(type_)


class Cmap:
    def __init__(self, atoms, type_):
        self.atom1, self.atom2, self.atom3, self.atom4, self.atom5 = atoms
        self.type = type_


class Structure:
    def __init__(self, spec):
        self.spec = spec
        self.atoms, self.residues = [], []
        for ridx, (rname, atoms) in enumerate(spec["residues"]):
            residue = Residue(ridx, rname)
            self.residues.append(residue)
            for name, type_, number in atoms:
                atom = Atom(len(self.atoms), name, type_, number, residue)
                self.atoms.append(atom)
                residue.atoms.append(atom)
        self.cmap_types = [f"map{i}" for i in range(spec.get("cmap_types", 0))]
        self.cmaps = [Cmap([self.atoms[i] for i in ids], self.cmap_types[t]) for ids, t in spec.get("cmaps", [])]


def load_file(prmtop, rst7):
    with open(prmtop) as fh:
        return Structure(json.load(fh))


class _GromacsTopologyFile:
    def __init__(self, structure):
        self.s = structure

    @classmethod
    def from_structure(cls, structure):
        return cls(structure)

    def write(self, path):
        out = ["[ defaults ]\n; nbfunc comb-rule gen-pairs fudgeLJ fudgeQQ\n1 2 yes 0.5 0.8333\n\n[ atomtypes ]\n"]
        for name in dict.fromkeys(a.type for a in self.s.atoms):
            out.append(f"{name} 6 12.0 0.0 A 0.3 0.4\n")
        out.append("\n")
        first_residue = 0
        counts = []
        for molecule, per_copy, copies in self.s.spec["molecules"]:
            out.append(f"[ moleculetype ]\n; Name            nrexcl\n{molecule}          3\n\n[ atoms ]\n")
            out.append(";   nr  type resnr residue atom cgnr charge mass\n")
            n = 0
            for residue in self.s.residues[first_residue : first_residue + per_copy]:
                for atom in residue.atoms:
                    n += 1
                    out.append(f"{n:6d} {atom.type:>8s} {residue.idx + 1:5d} {residue.name:>5s} {atom.name:>4s}\n")
            out.append("\n[ bonds ]\n; none\n\n")
            first_residue += per_copy * copies
            counts.append((molecule, copies))
        out.append("[ system ]\nGeneric title\n\n[ molecules ]\n; Compound       #mols\n")
        out += [f"{name:<18s}{count}\n" for name, count in counts]
        with open(path, "w") as fh:
            fh.write("".join(out))

    def save(self, path, overwrite=False):
        with open(path, "w") as fh:
            fh.write(f"mock gro of {len(self.s.atoms)} atoms\n")


class gromacs:
    GromacsTopologyFile = _GromacsTopologyFile
