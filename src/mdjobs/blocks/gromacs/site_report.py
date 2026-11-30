"""Distances (angstrom, minimum image, triclinic .gro box) from the first atom of a centre residue to named partner atoms:
the generalised fe_report.py. A report only: it never fails a stage."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

from ...core.errors import ConfigError
from .config import SiteReportConfig
from .topology import Gro, read_gro


def box_vectors(box: Sequence[float]) -> list[tuple[float, float, float]]:
    """The three box vectors of a .gro box line (v1x v2y v3z [v1y v1z v2x v2z v3x v3y])."""
    b = list(box)
    off = b[3:] if len(b) == 9 else [0.0] * 6
    return [(b[0], off[0], off[1]), (off[2], b[1], off[3]), (off[4], off[5], b[2])]


def minimum_image(d: list[float], vectors) -> list[float]:
    # the bond is ~2 A, so two passes over the box vectors are enough (legacy)
    for _ in range(2):
        for v in vectors:
            norm = sum(x * x for x in v)
            if norm > 0:
                shift = round(sum(a * b for a, b in zip(d, v, strict=True)) / norm)
                d = [a - b * shift for a, b in zip(d, v, strict=True)]
    return d


def distances(gro: Gro, config: SiteReportConfig) -> list[tuple[str, float]]:
    centre = next((a for a in gro.atoms if a.resname == config.centre.resname), None)
    if centre is None:
        raise ConfigError(f"no residue {config.centre.resname} in {gro.path}")
    vectors = box_vectors(gro.box)
    out = []
    for resname, atomname in config.partners:
        atom = next((a for a in gro.atoms if a.resname == resname and a.name == atomname), None)
        if atom is None:
            raise ConfigError(f"no atom {resname}:{atomname} in {gro.path}")
        d = minimum_image([atom.x - centre.x, atom.y - centre.y, atom.z - centre.z], vectors)
        out.append((f"{resname}:{atomname}", math.sqrt(sum(x * x for x in d)) * 10))
    return out


def line(path: str | Path, config: SiteReportConfig) -> str:
    label = "[Fe site]" if config.centre.resname == "FE1" else f"[{config.centre.resname} site]"
    return f"{label} " + ", ".join(f"{name} {value:.2f}" for name, value in distances(read_gro(path), config))
