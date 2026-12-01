"""Residue layout of an Amber parm7 (port of gamd_pipeline/scripts/topo_info.py, same output lines).

Solvent = WAT/HOH/SOL/TIP or a monovalent ion. Ca2+/Mg2+/Zn2+ count as solute (site metals)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ...core.errors import ConfigError

AMINO_ACIDS = frozenset(
    "ALA ARG ASN ASP CYS GLN GLU GLY HIS ILE LEU LYS MET PHE PRO SER THR TRP TYR VAL HID HIE HIP CYX CYM ASH GLH LYN HYP ACE "
    "NME NHE".split()
)
SOLVENT = frozenset("WAT HOH SOL TIP Na+ K+ Cl- Li+ Rb+ Cs+ F- Br- I-".split())


@dataclass(frozen=True)
class Topology:
    path: str
    natom: int
    nres: int
    labels: tuple[str, ...]
    pointers: tuple[int, ...]  # first atom (1-based) of each residue

    @property
    def n_solute(self) -> int:
        """Number of residues before the first solvent residue."""
        return next((i for i, x in enumerate(self.labels) if x in SOLVENT), self.nres)

    @property
    def solvent_contiguous(self) -> bool:
        return all(x in SOLVENT for x in self.labels[self.n_solute :])

    def last_atom(self, residue: int) -> int:
        return self.pointers[residue] - 1 if residue < self.nres else self.natom


def read_masses(path: str | Path) -> list[float]:
    """The MASS section of a parm7 (amu); empty when the file has none or cannot be read."""
    masses: list[float] = []
    inside = False
    try:
        with open(path) as fh:
            for line in fh:
                if line.startswith("%FLAG"):
                    inside = line.split()[1] == "MASS"
                elif inside and not line.startswith("%"):
                    masses += [float(x) for x in line.split()]
    except (OSError, ValueError, IndexError):
        return []
    return masses


def read_parm7(path: str | Path) -> Topology:
    sections: dict[str, list] = {}
    current = None
    try:
        with open(path) as fh:
            for line in fh:
                if line.startswith("%FLAG"):
                    current = line.split()[1]
                    sections[current] = []
                elif line.startswith("%"):
                    continue
                elif current in ("POINTERS", "RESIDUE_POINTER"):
                    sections[current] += [int(x) for x in line.split()]
                elif current == "RESIDUE_LABEL":
                    row = line.rstrip("\n")
                    sections[current] += [row[i : i + 4].strip() for i in range(0, len(row), 4)]
        natom, nres = sections["POINTERS"][0], sections["POINTERS"][11]
        labels, pointers = sections["RESIDUE_LABEL"][:nres], sections["RESIDUE_POINTER"][:nres]
    except (OSError, KeyError, IndexError, ValueError) as e:
        raise ConfigError(f"{path}: not a readable Amber parm7 topology ({type(e).__name__}: {e})") from e
    return Topology(str(path), natom, nres, tuple(labels), tuple(pointers))


def detect_nsolute(top: Topology) -> int:
    if not top.solvent_contiguous or top.n_solute == top.nres:
        raise ConfigError(
            f"{top.path}: cannot detect nsolute (the layout is not solute followed by water/ions); set system.nsolute"
        )
    return top.n_solute


def parse_range(text: str) -> tuple[int, int]:
    a, b = (int(x) for x in text.split("-")) if "-" in text else (int(text), int(text))
    return a, b


def check_ranges(top: Topology, protein: str, het: str) -> tuple[list[str], bool]:
    """The legacy `--check` report: residues at both edges of each range and the one after the solute. ok = ranges possible."""
    lines, ok, solute = [], True, top.n_solute
    for what, text in (("PROT_RES", protein), ("HET_RES", het)):
        if text.lower() == "none":
            lines.append(f"{what}: none")
            continue
        a, b = parse_range(text)
        if not 1 <= a <= b <= solute:
            lines.append(f"{what} {text}: outside the solute (1-{solute})")
            ok = False
            continue
        lines.append(
            f"{what} {text}: first {top.labels[a - 1]}{a}, last {top.labels[b - 1]}{b}  ({b - a + 1} residues; "
            f"atoms {top.pointers[a - 1]}-{top.last_atom(b)})"
        )
    lines.append(
        f"residue after the solute: {top.labels[solute]}{solute + 1}" if solute < top.nres else "no solvent found"
    )
    return lines, ok


def summary(top: Topology, shown_path: str) -> list[str]:
    solute = top.n_solute
    lines = [
        f"{shown_path}: {top.natom} atoms, {top.nres} residues",
        f"NSOLUTE (last solute residue) = {solute}; solvent residues {solute + 1}-{top.nres}; "
        f"solvent contiguous at the end: {top.solvent_contiguous}",
        "non-standard residue names inside the solute (name: count, first-last):",
    ]
    names: dict[str, list[int]] = {}
    for i, label in enumerate(top.labels[:solute]):
        if label not in AMINO_ACIDS:
            names.setdefault(label, []).append(i + 1)
    lines += [f"  {k}: {len(v)}, {v[0]}-{v[-1]}" for k, v in names.items()]
    lines.append("check the protein/site ranges with:  topo_info.py model.parm7 --check <PROT_RES> <HET_RES|none>")
    return lines
