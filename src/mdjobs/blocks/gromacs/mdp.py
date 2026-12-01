"""mdp rendering (run_opes_gmx.sh `fill`). The templates under mdp/ are byte-identical copies of the legacy ones.

Step counts are int(time/dt + 0.5) with dt read from each template (DEVIATIONS 5: the legacy script hard-coded 2 and 4 fs)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ...core.errors import ConfigError
from ..tokens import render_tokens

TEMPLATES = Path(__file__).parent / "mdp"
SYSTEM_TYPES = ("solution", "membrane")


def templates_for(system_type: str) -> Path:
    """solution = the legacy templates (byte-identical to opes_pipeline); membrane = the same stages with semi-isotropic
    pressure coupling in density, calpha and equil (DEVIATIONS: membrane OPES)."""
    if system_type == "solution":
        return TEMPLATES
    if system_type == "membrane":
        return TEMPLATES / "membrane"
    raise ConfigError(f"system.type '{system_type}' is not one of {', '.join(SYSTEM_TYPES)}")


STAGES = ("em1", "em2", "heat", "density", "calpha", "equil", "unbiased", "prod")


@dataclass(frozen=True)
class Lengths:
    temp: float = 310.0
    em1_steps: int = 3000
    em2_steps: int = 10000
    heat_ps: float = 100
    dens_ps: float = 500
    ca_ps: float = 1000
    equil_ns: float = 5
    unbiased_ns: float = 50
    prod_ns: float = 200
    save_ps: float = 20


def template_dt(text: str, name: str) -> float:
    m = re.search(r"^\s*dt\s*=\s*([0-9.]+)", text, re.M)
    if not m:
        raise ConfigError(f"{name}: no dt line")
    return float(m.group(1))


def steps(time_ps: float, dt_ps: float) -> int:
    return int(time_ps / dt_ps + 0.5)


def _number(value: float) -> str:
    """The way the legacy script passed numbers through: integers without a decimal point."""
    return str(int(value)) if float(value) == int(value) else repr(float(value))


def render(stage: str, template: str, lengths: Lengths) -> str:
    """Fill the @TOKENS@ of one stage template."""
    needs_dt = stage not in ("em1", "em2")
    dt = template_dt(template, f"{stage}.mdp") if needs_dt else 1.0
    values = {
        "T": _number(lengths.temp),
        "EM1_STEPS": str(lengths.em1_steps),
        "EM2_STEPS": str(lengths.em2_steps),
        "HEAT_PS": _number(lengths.heat_ps),
        "HEAT_RAMP_PS": f"{0.8 * lengths.heat_ps:g}",
    }
    per_stage = {
        "heat": ("HEAT_STEPS", lengths.heat_ps),
        "density": ("DENS_STEPS", lengths.dens_ps),
        "calpha": ("CA_STEPS", lengths.ca_ps),
        "equil": ("EQUIL_STEPS", lengths.equil_ns * 1000),
        "unbiased": ("UNB_STEPS", lengths.unbiased_ns * 1000),
        "prod": ("PROD_STEPS", lengths.prod_ns * 1000),
    }
    if stage in per_stage:
        token, time_ps = per_stage[stage]
        values[token] = str(steps(time_ps, dt))
    if "@XTC_STRIDE@" in template:
        values["XTC_STRIDE"] = str(steps(lengths.save_ps, dt))
    return render_tokens(template, values, f"{stage}.mdp")


def render_all(source: Path, outdir: Path, lengths: Lengths, stages=STAGES) -> list[str]:
    """Render source/<stage>.mdp into outdir/<stage>.mdp for each stage. A stage missing from `source` (the membrane folder
    holds only the NPT stages) is taken from the solution templates."""
    outdir.mkdir(parents=True, exist_ok=True)
    written = []
    for stage in stages:
        template = source / f"{stage}.mdp"
        if not template.is_file():
            template = TEMPLATES / f"{stage}.mdp"
        if not template.is_file():
            raise ConfigError(f"mdp template {template} not found")
        (outdir / f"{stage}.mdp").write_text(render(stage, template.read_text(), lengths))
        written.append(f"{stage}.mdp")
    return written


def with_seed(text: str, seed: int) -> str:
    """Set ld-seed (production only, before prod.tpr exists): replace the line if present, else append it."""
    if re.search(r"^ld[-_]seed", text, re.M | re.I):
        return re.sub(r"^ld[-_]seed.*", f"ld-seed = {seed}", text, flags=re.M | re.I)
    return text + f"ld-seed                  = {seed}\n"
