"""Preset `helix_alpharmsd`: the plumed.dat and molinfo_helix.pdb of opes_pipeline/make_plumed.py, byte for byte.

OPES-explore on the helicity (ALPHARMSD) of a residue range (optionally a second range: 2D), with printed-only monitor
ranges and six-residue windows, the end-to-end distance and radius of gyration; or, with monitor=True, no bias at all."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ....core.errors import ConfigError
from .. import biases, cvs, molinfo
from ..writer import document

MOLINFO_FILE = "molinfo_helix.pdb"


@dataclass(frozen=True)
class HelixSpec:
    first: int = 172
    last: int = 198
    first2: int = 0  # second biased CV (2D); 0 = none
    last2: int = 0
    monitor_ranges: tuple[tuple[int, int], ...] = ()
    monitor_windows: tuple[int, int] | None = None
    ee_first: int = 172
    ee_last: int = 198
    r0: float = 0.08
    temperature: float = 310.0
    barrier: float = 50.0  # kJ/mol
    pace: int = 500
    sigma_min: float = 0.1
    colvar_stride: int = 500
    state_stride: int = 50000
    flush: int = 0  # 0 = state_stride
    gly: str = "HA1"
    cvarg: str = "helix.lessthan"
    restart: bool = False
    monitor: bool = False  # unbiased run: only print

    @property
    def two_dimensional(self) -> bool:
        return self.first2 > 0 and self.last2 > 0


@dataclass
class HelixInput:
    plumed_dat: str
    molinfo_pdb: str
    cv_residues: str  # e.g. "172ALA 173GLY ..." (for the log)


def _monitors(spec: HelixSpec) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for lo, hi in spec.monitor_ranges:
        if (lo, hi) != (spec.first, spec.last) and (lo, hi) not in out:
            out.append((lo, hi))
    return out


def build(atoms: Sequence, n_protein: int, spec: HelixSpec) -> HelixInput:
    """`atoms`: the gro atoms in file order; `n_protein`: number of protein atoms at the start of the file."""
    two = spec.two_dimensional
    monitors = _monitors(spec)
    windows: list[int] = []
    low_w = high_w = 0
    if spec.monitor_windows:
        low_w, high_w = spec.monitor_windows
        windows = list(range(low_w, high_w - 4))
        if not windows:
            raise ConfigError("monitor windows need a range of at least 6 residues")
    lows = (
        [spec.first, spec.ee_first]
        + ([low_w] if windows else [])
        + ([spec.first2] if two else [])
        + [m[0] for m in monitors]
    )
    highs = (
        [spec.last, spec.ee_last]
        + ([high_w] if windows else [])
        + ([spec.last2] if two else [])
        + [m[1] for m in monitors]
    )
    rows = molinfo.records(atoms, n_protein, min(lows), max(highs), spec.gly)

    protein = atoms[:n_protein]
    ca = [a.serial for a in protein if a.name == "CA" and spec.ee_first <= a.resnr <= spec.ee_last]
    if not ca:
        raise ConfigError(f"no CA atoms in the end-to-end range {spec.ee_first}-{spec.ee_last}")
    sequence = " ".join(
        f"{a.resnr}{a.resname}" for a in protein if a.name == "CA" and spec.first <= a.resnr <= spec.last
    )

    lines = [
        cvs.wholemolecules(1, n_protein),
        cvs.molinfo(MOLINFO_FILE),
        cvs.alpharmsd("helix", spec.first, spec.last, spec.r0),
    ]
    if two:
        lines.append(cvs.alpharmsd("helix2", spec.first2, spec.last2, spec.r0))
    lines += [cvs.alpharmsd(f"w{w}", w, w + 5, spec.r0) for w in windows]
    lines += [cvs.alpharmsd(f"hm_{lo}_{hi}", lo, hi, spec.r0) for lo, hi in monitors]
    lines += [cvs.distance("ee", ca[0], ca[-1]), cvs.gyration("rg", ca)]

    biased = [spec.cvarg] + ([cvs.component("helix2", spec.cvarg)] if two else [])
    window_args = [cvs.component(f"w{w}", spec.cvarg) for w in windows]
    monitor_args = [cvs.component(f"hm_{lo}_{hi}", spec.cvarg) for lo, hi in monitors]
    flush = spec.flush or spec.state_stride
    if spec.monitor:
        if windows:
            lines.append(biases.print_line(spec.colvar_stride, window_args, "unbiased_windows.dat"))
        lines.append(biases.print_line(spec.colvar_stride, biased + monitor_args + ["ee", "rg"], "unbiased_colvar.dat"))
        lines.append(biases.flush(flush))
    else:
        if windows:
            lines.append(biases.print_line(spec.colvar_stride, window_args, "windows.dat"))
        lines.append(
            biases.opes_explore(
                biased,
                pace=spec.pace,
                barrier=spec.barrier,
                temperature=spec.temperature,
                sigma_min=spec.sigma_min,
                state_stride=spec.state_stride,
                restart=spec.restart,
            )
        )
        columns = biased + monitor_args + ["ee", "rg", "opes.bias", "opes.rct", "opes.zed", "opes.neff", "opes.nker"]
        lines.append(biases.print_line(spec.colvar_stride, columns, "COLVAR"))
        lines.append(biases.flush(flush))
    return HelixInput(document(lines, restart=spec.restart), molinfo.pdb(rows), sequence)
