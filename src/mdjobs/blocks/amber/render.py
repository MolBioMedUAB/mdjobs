"""Rendering of the 01..07 inputs (port of gamd_pipeline/scripts/render_inputs.py). The templates under templates/ are
byte-identical copies of the legacy ones. Rendered once, at build (DEVIATIONS 1)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ...core.errors import ConfigError
from ..tokens import render_tokens
from .namelist import number

TEMPLATES = Path(__file__).parent / "templates"
PROD_STAGE = "07_Prod"


@dataclass(frozen=True)
class RenderSpec:
    system_type: str  # solution | membrane
    protein_residues: str
    het_residues: str  # "none" or a-b
    nsolute: int
    temp_k: float
    cut_a: float
    barostat: str  # berendsen | mc
    prod_ns: int
    traj_ps: float


def template_names(system_type: str) -> list[str]:
    """Stage names of a system type, in name order (01_Min ... 07_Prod)."""
    return sorted(p.stem for p in (TEMPLATES / system_type).glob("*.in"))


def setup_names(system_type: str) -> list[str]:
    return [n for n in template_names(system_type) if int(n[:2]) < int(PROD_STAGE[:2])]


def tokens(spec: RenderSpec, prod_dt: float) -> dict[str, str]:
    het = "" if spec.het_residues.lower() == "none" else spec.het_residues
    pm, nsol = spec.protein_residues, spec.nsolute
    bb, ca = f":{pm}@CA,C,N", f":{pm}@CA"
    if het:
        bb, ca = f":{het} | " + bb, f":{het} | " + ca
    het_txt = f" + hetero residues {het}" if het else ""
    if spec.barostat == "mc":
        baro = " barostat=2,"
    else:
        baro = " barostat=1, taup=1.0," if spec.system_type == "solution" else " barostat=1,"
    return {
        "@TEMP@": f"{spec.temp_k:.1f}",
        "@CUT@": f"{spec.cut_a:.1f}",
        "@SOLUTE_MASK@": f":1-{nsol}",
        "@SOLUTE_HEAVY@": f":1-{nsol} & !@H=",
        "@RESTR_BB@": bb,
        "@RESTR_CA@": ca,
        "@DESC_HEAVY@": f"residues 1-{nsol}, no hydrogens",
        "@DESC_SOLUTE@": f"residues 1-{nsol}",
        "@DESC_BB@": f"protein backbone N,CA,C ({pm})" + het_txt,
        "@DESC_CA@": f"protein CA ({pm})" + het_txt,
        "@PROD_NS@": str(spec.prod_ns),
        # from the template's own dt (DEVIATIONS 5); at the legacy 2 fs this is prod_ns*500000 and traj_ps*500
        "@NSTLIM_PROD@": str(int(spec.prod_ns * int(1000 / prod_dt + 1e-6))),
        "@NTWX_PROD@": str(int(round(spec.traj_ps / prod_dt))),
        "@BAROSTAT@": baro,
        "@BARO_TEXT@": "Monte Carlo" if spec.barostat == "mc" else "Berendsen",
    }


def render_inputs(spec: RenderSpec, outdir: str | Path) -> list[str]:
    """Write outdir/NN_Name.in for every template of the system type; returns the file names."""
    source = TEMPLATES / spec.system_type
    if not source.is_dir():
        raise ConfigError(f"no Amber templates for system type '{spec.system_type}' (solution | membrane)")
    prod_dt = number((source / f"{PROD_STAGE}.in").read_text(), "dt", f"{PROD_STAGE}.in")
    values = tokens(spec, prod_dt)
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    written = []
    for template in sorted(source.glob("*.in")):
        (outdir / template.name).write_text(render_tokens(template.read_text(), values, template.name))
        written.append(template.name)
    return written
