"""The MOLINFO structure for ALPHARMSD: N, CA, CB, C, O of the residues around the CVs, and for glycine the hydrogen at the
L-CB position (Amber HA3) under the name this PLUMED build expects (HA1 or HA2). The PDB serial is the gro atom number."""

from __future__ import annotations

from collections.abc import Sequence

from ...core.errors import ConfigError

RESIDUE_NAMES = {
    "HIE": "HIS",
    "HID": "HIS",
    "HIP": "HIS",
    "CYX": "CYS",
    "CYM": "CYS",
    "ASH": "ASP",
    "GLH": "GLU",
    "LYN": "LYS",
}
PADDING = 12


def records(atoms: Sequence, n_protein: int, low: int, high: int, gly_name: str) -> list[tuple]:
    """(serial, name, residue name, residue number, x, y, z in angstrom) of the atoms MOLINFO needs."""
    out = []
    for atom in atoms[:n_protein]:
        if not low - PADDING <= atom.resnr <= high + PADDING:
            continue
        keep, name = atom.name in ("N", "CA", "CB", "C", "O"), atom.name
        if atom.resname == "GLY" and atom.name == "HA3":
            keep, name = True, gly_name
        if keep:
            out.append(
                (
                    atom.serial,
                    name,
                    RESIDUE_NAMES.get(atom.resname, atom.resname),
                    atom.resnr,
                    atom.x * 10,
                    atom.y * 10,
                    atom.z * 10,
                )
            )
    if not out:
        raise ConfigError("no atoms found for the CV residues; check the .gro and the CV residue ranges")
    if max(r[0] for r in out) >= 100000:
        raise ConfigError("CV atoms beyond number 99999: the PDB serial field of MOLINFO cannot hold them")
    return out


def pdb(rows: Sequence[tuple]) -> str:
    lines = []
    for serial, name, resname, resnr, x, y, z in rows:
        field = (" " + name.ljust(3)) if len(name) < 4 else name
        lines.append(
            f"ATOM  {serial % 100000:5d} {field} {resname:>3s} A{resnr:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00\n"
        )
    return "".join(lines) + "END\n"
