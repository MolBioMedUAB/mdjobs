"""A synthetic GROMACS system for the opes tests: a protein of residues 168-202 (two glycines and a HIE inside 172-198), an
FE1 residue that ends the protein, and three waters. Big enough for the legacy make_plumed.py defaults (CV 172-198)."""

from __future__ import annotations

from pathlib import Path

FIRST_RESIDUE, LAST_RESIDUE = 168, 202
GLYCINES = (176, 190)
HIE = 180
SOURCE_STEP = 1000  # step stored in the synthetic unbiased.cpt of a source run


def _residue_atoms(resnr: int) -> tuple[str, list[str]]:
    if resnr in GLYCINES:
        return "GLY", ["N", "H", "CA", "HA2", "HA3", "C", "O"]
    name = "HIE" if resnr == HIE else "ALA"
    return name, ["N", "H", "CA", "HA", "CB", "C", "O"]


def gro_text(title: str = "synthetic opes test system") -> str:
    rows: list[tuple[int, str, str]] = []
    for resnr in range(FIRST_RESIDUE, LAST_RESIDUE + 1):
        resname, names = _residue_atoms(resnr)
        rows += [(resnr, resname, n) for n in names]
    rows.append((LAST_RESIDUE + 1, "FE1", "FE"))
    for k in range(3):
        rows += [(LAST_RESIDUE + 2 + k, "SOL", n) for n in ("OW", "HW1", "HW2")]
    lines = [title, f"{len(rows):5d}"]
    for i, (resnr, resname, name) in enumerate(rows):
        x = 0.5 + 0.013 * (i % 97)
        y = 0.7 + 0.021 * (i % 53)
        z = 1.1 + 0.017 * (i % 71)
        lines.append(f"{resnr:5d}{resname:<5s}{name:>5s}{i + 1:5d}{x:8.3f}{y:8.3f}{z:8.3f}")
    lines.append("   5.00000   5.00000   5.00000")
    return "\n".join(lines) + "\n"


def n_atoms() -> int:
    return int(gro_text().splitlines()[1])


def write_system(directory: Path, stem: str = "alox5") -> dict[str, Path]:
    """<stem>.top, <stem>.gro and <stem>.ndx in `directory`."""
    directory.mkdir(parents=True, exist_ok=True)
    n = n_atoms()
    solute = n - 9
    paths = {
        "top": directory / f"{stem}.top",
        "gro": directory / f"{stem}.gro",
        "ndx": directory / f"{stem}.ndx",
    }
    paths["top"].write_text(
        "; synthetic self-contained topology (the mock grompp only reads it)\n[ system ]\nsynthetic\n"
    )
    paths["gro"].write_text(gro_text())
    paths["ndx"].write_text(
        "[ System ]\n"
        + " ".join(map(str, range(1, n + 1)))
        + "\n[ Solute ]\n"
        + " ".join(map(str, range(1, solute + 1)))
        + "\n"
    )
    return paths


def write_legacy_source(directory: Path, variant: str = "HA1 helix.lessthan", mdp_dir: Path | None = None) -> Path:
    """A finished legacy run folder as setup_helix_cv_run.sh expects it: system files, unbiased.gro/.cpt, plumed_variant.txt
    and mdp/ (copied from `mdp_dir`)."""
    import shutil

    write_system(directory)
    (directory / "unbiased.gro").write_text(gro_text("unbiased end of a finished source run"))
    (directory / "unbiased.cpt").write_text(f'{{"step": {SOURCE_STEP}}}\n')
    (directory / "plumed_variant.txt").write_text(variant + "\n")
    if mdp_dir is not None:
        shutil.copytree(mdp_dir, directory / "mdp")
    return directory
