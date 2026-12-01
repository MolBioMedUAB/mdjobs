"""The cpptraj analyses of md_pipeline/analysis/*.trajin, with masks taken from the job instead of fixed residue numbers
(CLAUDE.md §8). Each preset gives the script and the files it writes, relative to the job directory."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ...core.errors import ConfigError

DEFAULT_TRAJ = ("07_Prod_*.nc", "08_Long_*.nc")  # the legacy trajin lines


@dataclass(frozen=True)
class Context:
    protein_residues: str  # e.g. "1-673"
    nsolute: int
    reference: str = "02_Min2.rst7"  # end of the second minimisation
    trajectories: tuple[str, ...] = DEFAULT_TRAJ
    sites: tuple[tuple[str, str, str], ...] = ()  # (name, mask a, mask b)

    @property
    def protein_ca(self) -> str:
        return f":{self.protein_residues}@CA"


PRESETS = ("image", "prot_rmsd", "site_check", "solution_check", "strip_solvent")


def parse_site(text: str) -> tuple[str, str, str]:
    """'fe_asn=:554@OD1,:674@FE' -> ('fe_asn', ':554@OD1', ':674@FE')."""
    name, sep, masks = text.partition("=")
    parts = masks.split(",")
    if not sep or len(parts) != 2 or not name or not all(parts):
        raise ConfigError(f"--site '{text}': write NAME=MASK,MASK, e.g. fe_asn=:554@OD1,:674@FE")
    return name, parts[0], parts[1]


def _trajin(job_dir: Path, context: Context, suffix: str = "") -> list[str]:
    present = [p for p in context.trajectories if any(job_dir.glob(p))]
    if not present:
        raise ConfigError(f"no trajectory matching {', '.join(context.trajectories)} in {job_dir}")
    return [f"trajin {p}{suffix}" for p in present]


def _needs(job_dir: Path, *names: str) -> None:
    missing = [n for n in names if not (job_dir / n).exists()]
    if missing:
        hint = " (run the preset 'image' first)" if "image.nc" in missing else ""
        raise ConfigError(f"missing in {job_dir}: {', '.join(missing)}{hint}")


def script(preset: str, job_dir: Path, context: Context) -> tuple[str, list[str]]:
    """(cpptraj input, output files). Raises ConfigError when an input is missing."""
    ca = context.protein_ca
    if preset == "image":
        lines = _trajin(job_dir, context) + [f"autoimage anchor {ca}", "trajout image.nc netcdf", "run"]
        outputs = ["image.nc"]
    elif preset == "prot_rmsd":
        _needs(job_dir, context.reference, "image.nc")
        lines = [f"reference {context.reference} [ref]", "trajin image.nc"]
        lines += [f"rmsd CA_all {ca} ref [ref] out prot_rmsd.dat", "run"]
        outputs = ["prot_rmsd.dat"]
    elif preset == "site_check":
        if not context.sites:
            raise ConfigError("site_check needs at least one --site NAME=MASK,MASK")
        _needs(job_dir, context.reference, "image.nc")
        lines = [f"reference {context.reference} [ref]", "trajin image.nc", f"rms fitprot {ca} ref [ref]"]
        lines += [f"distance {name} {a} {b} out site_distances.dat" for name, a, b in context.sites]
        lines += ["run"]
        outputs = ["site_distances.dat"]
    elif preset == "solution_check":  # raw (unimaged) trajectories, every 10th frame: minimage is slow
        lines = _trajin(job_dir, context, " 1 last 10")
        lines += ["vector Box box out box.dat", "volume Vol out volume.dat", f"radgyr Rg {ca} out radgyr.dat"]
        lines += [f"minimage MinImg {ca} {ca} out min_image.dat", "run"]
        outputs = ["box.dat", "volume.dat", "radgyr.dat", "min_image.dat"]
    elif preset == "strip_solvent":
        _needs(job_dir, "image.nc")
        lines = ["trajin image.nc", f"strip !(:1-{context.nsolute})", "trajout dry.nc netcdf", "run"]
        outputs = ["dry.nc"]
    else:
        raise ConfigError(f"unknown preset '{preset}' (presets: {', '.join(PRESETS)})")
    return "".join(f"{line}\n" for line in lines), outputs


def sites_from(texts: Sequence[str]) -> tuple[tuple[str, str, str], ...]:
    return tuple(parse_site(t) for t in texts)
