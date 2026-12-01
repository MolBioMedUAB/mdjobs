"""plumed.dat for the general `plumed:` block: atom selections resolved against the .gro/.ndx, one line per CV and bias.

Modes: `probe` (CVs and biases, flushed every step), `monitor` (CVs only, unbiased_colvar.dat), `production` (COLVAR)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ...core.errors import ConfigError
from . import biases, cvs, molinfo
from .config import AtomSelection, PlumedBlock, parse_range
from .writer import document

MOLINFO_FILE = "molinfo_helix.pdb"  # the name of the helix preset, which the variant probe and staging know
FLUSH_STRIDE = 5000  # without OPES (which flushes with its state)


@dataclass(frozen=True)
class System:
    atoms: Sequence  # the .gro atoms in file order
    n_protein: int
    groups: Mapping[str, Sequence[int] | None]  # index groups of system.ndx; None = the name is used twice


@dataclass
class Result:
    plumed_dat: str
    molinfo_pdb: str | None  # only with an alpharmsd CV
    resolved: list[str]  # "name.field: atoms" for the log


def select(system: System, selection: AtomSelection) -> list[int]:
    """Atom numbers (1-based) of one selection."""
    if selection.group is not None:
        if selection.group not in system.groups:
            raise ConfigError(f"no group '{selection.group}' in the index file (it has {', '.join(system.groups)})")
        if system.groups[selection.group] is None:
            raise ConfigError(f"the index file has more than one group '{selection.group}'; rename or remove one")
        picked = list(system.groups[selection.group])
        if not picked or max(picked) > len(system.atoms):
            raise ConfigError(f"index group '{selection.group}' is empty or goes beyond the atoms of the .gro")
        return picked
    if selection.resname is not None:
        wanted = [a for a in system.atoms if a.resname == selection.resname]
        what = f"resname {selection.resname}"
    else:
        if selection.residues is not None:
            first, last = parse_range(selection.residues)
        else:
            first = last = selection.residue
        wanted = [a for a in system.atoms if first <= a.resnr <= last]
        what = f"residue {selection.residues or selection.residue}"
        # .gro residue numbers wrap around and restart: one number must mean one residue
        for number in range(first, last + 1):
            serials = [a.serial for a in wanted if a.resnr == number]
            if not serials:
                raise ConfigError(f"{what}: the .gro has no residue {number}")
            if serials[-1] - serials[0] + 1 != len(serials):
                raise ConfigError(f"{what}: residue number {number} occurs more than once in the .gro; use a group")
    if not wanted:
        raise ConfigError(f"{what}: no atoms in the .gro")
    if not selection.atoms:
        return [a.serial for a in wanted]
    absent = [n for n in selection.atoms if not any(a.name == n for a in wanted)]
    if absent:
        raise ConfigError(f"{what}: no atom named {', '.join(absent)}")
    return [a.serial for a in wanted if a.name in selection.atoms]


def select_all(system: System, selections: Sequence[AtomSelection]) -> list[int]:
    return list(dict.fromkeys(n for s in selections for n in select(system, s)))


def _describe(system: System, numbers: Sequence[int]) -> str:
    shown = []
    for n in numbers[:4]:
        atom = system.atoms[n - 1]
        shown.append(f"{atom.resnr}{atom.resname}:{atom.name} ({n})")
    return f"{len(numbers)} atom(s): {', '.join(shown)}" + (", ..." if len(numbers) > 4 else "")


def build(
    system: System,
    spec: PlumedBlock,
    *,
    temperature: float,
    mode: str,
    gly: str,
    cvarg: str,
    restart: bool,
    references: Mapping[str, str],
) -> Result:
    """`gly` and `cvarg` are the probed ALPHARMSD variant; `references` maps an rmsd CV name to the path of its PDB as seen
    from the folder plumed.dat is written to."""
    lines = [cvs.wholemolecules(1, system.n_protein)]
    resolved: list[str] = []
    helices = [parse_range(cv.residues) for cv in spec.cvs if cv.type == "alpharmsd"]
    pdb = None
    if helices:
        numbers = [a.resnr for a in system.atoms[: system.n_protein] if a.name == "CA"]
        ca = set(numbers)
        twice = sorted({r for r in ca if numbers.count(r) > 1 and any(a <= r <= b for a, b in helices)})
        if twice:
            raise ConfigError(f"alpharmsd: residue number(s) {twice[:5]} occur more than once in the protein")
        for first, last in helices:
            if any(r not in ca for r in range(first, last + 1)):
                raise ConfigError(f"alpharmsd {first}-{last}: not every residue is a protein residue with a CA atom")
        low, high = min(h[0] for h in helices), max(h[1] for h in helices)
        pdb = molinfo.pdb(molinfo.records(system.atoms, system.n_protein, low, high, gly))
        lines.append(cvs.molinfo(MOLINFO_FILE))

    def atoms(name: str, selections: Sequence[AtomSelection]) -> list[int]:
        numbers = select_all(system, selections)
        resolved.append(f"{name}: {_describe(system, numbers)}")
        return numbers

    def centre(label: str, numbers: list[int]) -> int | str:
        if len(numbers) == 1:
            return numbers[0]
        lines.append(cvs.com(label, numbers))
        return label

    args: dict[str, str] = {}  # CV name -> the argument name biases and PRINT use
    for cv in spec.cvs:
        args[cv.name] = cv.name
        if cv.type == "distance":
            a = centre(f"{cv.name}_a", atoms(f"{cv.name}.a", cv.a))
            b = centre(f"{cv.name}_b", atoms(f"{cv.name}.b", cv.b))
            lines.append(cvs.distance(cv.name, a, b))
        elif cv.type == "coordination":
            a_atoms, b_atoms = atoms(f"{cv.name}.a", cv.a), atoms(f"{cv.name}.b", cv.b)
            lines.append(cvs.coordination(cv.name, a_atoms, b_atoms, cv.r0_nm, cv.nn, cv.mm))
        elif cv.type == "torsion":
            four = []
            for i, selection in enumerate(cv.atoms, 1):
                one = atoms(f"{cv.name}.atoms[{i}]", [selection])
                if len(one) != 1:
                    raise ConfigError(f"{cv.name}.atoms[{i}] must be one atom, it is {len(one)}")
                four.append(one[0])
            lines.append(cvs.torsion(cv.name, four))
        elif cv.type == "gyration":
            lines.append(cvs.gyration(cv.name, atoms(f"{cv.name}.atoms", cv.atoms)))
        elif cv.type == "rmsd":
            lines.append(cvs.rmsd(cv.name, references[cv.name], cv.rmsd_type))
        else:
            lines.append(cvs.alpharmsd(cv.name, *parse_range(cv.residues), cv.r0_nm))
            args[cv.name] = cvs.component(cv.name, cvarg)

    stride = spec.print.stride
    printed = [args[cv.name] for cv in spec.cvs]
    bias = spec.bias
    flush = bias.opes.state_stride if bias.opes else FLUSH_STRIDE
    if mode == "monitor":
        lines.append(biases.print_line(stride, printed, "unbiased_colvar.dat"))
        lines.append(biases.flush(flush))
        return Result(document(lines), pdb, resolved)
    if opes := bias.opes:
        lines.append(
            biases.opes(
                [args[n] for n in opes.args],
                explore=opes.type == "opes_explore",
                pace=opes.pace,
                barrier=opes.barrier_kj,
                temperature=temperature,
                sigma=opes.sigma,
                sigma_min=opes.sigma_min,
                state_stride=opes.state_stride,
                restart=restart,
            )
        )
        printed += [f"opes.{c}" for c in ("bias", "rct", "zed", "neff", "nker")]
    if metad := bias.metad:
        lines.append(
            biases.metad(
                [args[n] for n in metad.args],
                sigma=metad.sigma,
                height=metad.height_kj,
                pace=metad.pace,
                biasfactor=metad.biasfactor,
                temperature=temperature,
            )
        )
        printed.append("metad.bias")
    for i, wall in enumerate(bias.walls, 1):
        lines.append(biases.wall(f"wall{i}", wall.type, args[wall.arg], wall.at, wall.kappa, wall.exp))
        printed.append(f"wall{i}.bias")
    for i, r in enumerate(bias.restraints, 1):
        lines.append(biases.restraint(f"restraint{i}", args[r.arg], r.at, r.kappa))
        printed.append(f"restraint{i}.bias")
    for i, m in enumerate(bias.moving, 1):
        points = [(p.step, p.at, p.kappa) for p in m.schedule]
        lines.append(biases.moving_restraint(f"moving{i}", args[m.arg], points))
        printed += [f"moving{i}.bias", f"moving{i}.{args[m.arg]}_work"]
    lines.append(biases.print_line(stride, printed, "COLVAR"))
    lines.append(biases.flush(1 if mode == "probe" else flush))
    return Result(document(lines, restart=restart), pdb, resolved)
