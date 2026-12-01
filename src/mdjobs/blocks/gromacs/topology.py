"""Reading .gro, .ndx and .top files (only what the checks and builders need)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ...core.errors import ConfigError


@dataclass(frozen=True)
class Atom:
    serial: int  # 1-based position in the file = GROMACS/PLUMED atom number
    resnr: int
    resname: str
    name: str
    x: float  # nm
    y: float
    z: float


@dataclass(frozen=True)
class Gro:
    path: str
    atoms: tuple[Atom, ...]
    box: tuple[float, ...]  # 3 or 9 numbers, as written


def read_gro(path: str | Path) -> Gro:
    try:
        lines = Path(path).read_text().splitlines()
        n = int(lines[1])
        atoms = []
        for i, line in enumerate(lines[2 : 2 + n]):
            atoms.append(
                Atom(
                    i + 1,
                    int(line[0:5]),
                    line[5:10].strip(),
                    line[10:15].strip(),
                    float(line[20:28]),
                    float(line[28:36]),
                    float(line[36:44]),
                )
            )
        box = tuple(float(x) for x in lines[2 + n].split())
        if len(atoms) != n:
            raise ValueError(f"{len(atoms)} atom lines for {n} atoms")
    except (OSError, ValueError, IndexError) as e:
        raise ConfigError(f"{path}: not a readable .gro file ({type(e).__name__}: {e})") from e
    return Gro(str(path), tuple(atoms), box)


def gro_complete(path: str | Path) -> bool:
    """True when the file has as many atom lines as it announces plus the box line (a cut-off write fails this)."""
    try:
        with open(path, errors="replace") as fh:
            fh.readline()
            n = int(fh.readline())
            count = 0
            last = ""
            for line in fh:
                count += 1
                last = line
        return count >= n + 1 and last.endswith("\n")
    except (OSError, ValueError):
        return False


def protein_atom_count(gro: Gro, end_resname: str) -> int:
    """Number of atoms before the first residue named `end_resname` (legacy: FE1; MCPB residues sit inside the chain)."""
    for atom in gro.atoms:
        if atom.resname == end_resname:
            return atom.serial - 1
    raise ConfigError(
        f"{gro.path}: no residue named {end_resname}; set system.protein_end_resname or system.protein_atoms"
    )


def ca_residues(atoms: Sequence[Atom], n_protein: int) -> set[int]:
    return {a.resnr for a in atoms[:n_protein] if a.name == "CA"}


def ndx_groups(path: str | Path) -> list[str]:
    try:
        return [
            line.strip()[1:-1].strip() for line in Path(path).read_text().splitlines() if line.strip().startswith("[")
        ]
    except OSError as e:
        raise ConfigError(f"{path}: not a readable index file ({e})") from e


def ndx_atoms(path: str | Path) -> dict[str, list[int] | None]:
    """{group name: atom numbers} of an index file; None for a name that heads more than one group."""
    groups: dict[str, list[int] | None] = {}
    current: list[int] | None = None
    try:
        for raw in Path(path).read_text().splitlines():
            line = raw.split(";")[0].strip()
            if line.startswith("["):
                name, current = line[1:-1].strip(), []
                groups[name] = None if name in groups else current
            elif line:
                if current is None:
                    raise ValueError("atom numbers before the first [ group ]")
                current.extend(int(x) for x in line.split())
    except (OSError, ValueError) as e:
        raise ConfigError(f"{path}: not a readable index file ({e})") from e
    return groups


def local_includes(top: str | Path) -> list[str]:
    """#include targets that exist next to the topology: such a .top is not self-contained and copies would miss them."""
    base = Path(top).parent
    out = []
    try:
        text = Path(top).read_text(errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#include"):
            target = line.split(None, 1)[1].strip().strip('"<>')
            if (base / target).is_file():
                out.append(target)
    return out
