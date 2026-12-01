"""Collective-variable lines. Each function returns one plumed.dat line."""

from __future__ import annotations

from collections.abc import Sequence


def molinfo(structure: str, moltype: str = "protein") -> str:
    return f"MOLINFO MOLTYPE={moltype} STRUCTURE={structure}"


def wholemolecules(first_atom: int, last_atom: int) -> str:
    return f"WHOLEMOLECULES ENTITY0={first_atom}-{last_atom}"


def alpharmsd(label: str, first_residue: int, last_residue: int, r0: float) -> str:
    """Helicity of a residue range: number of six-residue segments close to an ideal alpha helix (DRMSD, r0 in nm)."""
    return (
        f"{label}: ALPHARMSD RESIDUES={first_residue}-{last_residue} TYPE=DRMSD "
        f"LESS_THAN={{RATIONAL R_0={r0} NN=8 MM=12}}"
    )


def com(label: str, atoms: Sequence[int]) -> str:
    return f"{label}: COM ATOMS=" + ",".join(map(str, atoms))


def coordination(
    label: str, group_a: Sequence[int], group_b: Sequence[int], r0: float, nn: int | None, mm: int | None
) -> str:
    a, b = ",".join(map(str, group_a)), ",".join(map(str, group_b))
    line = f"{label}: COORDINATION GROUPA={a} GROUPB={b} R_0={r0}"
    return line + (f" NN={nn}" if nn is not None else "") + (f" MM={mm}" if mm is not None else "")


def torsion(label: str, atoms: Sequence[int]) -> str:
    return f"{label}: TORSION ATOMS=" + ",".join(map(str, atoms))


def rmsd(label: str, reference: str, kind: str) -> str:
    return f"{label}: RMSD REFERENCE={reference} TYPE={kind}"


def distance(label: str, atom_a: int | str, atom_b: int | str) -> str:
    return f"{label}: DISTANCE ATOMS={atom_a},{atom_b}"


def gyration(label: str, atoms: Sequence[int]) -> str:
    return f"{label}: GYRATION TYPE=RADIUS ATOMS=" + ",".join(map(str, atoms))


def component(label: str, cvarg: str) -> str:
    """The argument name of an ALPHARMSD: `label.lessthan` when the PLUMED build wants it, else `label`."""
    return f"{label}.lessthan" if cvarg.endswith(".lessthan") else label
