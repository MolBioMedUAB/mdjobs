"""Which trajectory frames to extract at chosen CV values: the selection of opes_pipeline/helpers/extract_cv_frames.sh.
Frames are multiples of the xtc stride, the last two strides are left out (the file may still be written), at most `nper` per
target and at least `min_sep_ps` apart; plus the frame with the largest CV."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Frame:
    tag: str  # the target as given, or "max"
    time_ps: int
    cv: float

    def line(self) -> str:
        return f"{self.tag} {self.time_ps} {self.cv:.3f}"

    def filename(self) -> str:
        return f"cv{self.tag}_t{self.time_ps}ps_cv{self.cv:.3f}.pdb"


def rows_of(lines: Iterable[str], column: int = 1) -> list[tuple[float, float]]:
    """(time, CV) of the COLVAR data lines, dropping lines whose time does not increase (restart overlaps)."""
    out: list[tuple[float, float]] = []
    last: float | None = None
    for line in lines:
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split()
        if len(parts) <= column:  # the last line of a running COLVAR may be half written
            continue
        t = float(parts[0])
        if last is not None and t <= last:
            continue
        last = t
        out.append((t, float(parts[column])))
    return out


def select(
    rows: Sequence[tuple[float, float]],
    targets: Sequence[str],
    nper: int = 2,
    tol: float = 0.3,
    stride_ps: float = 20,
    min_sep_ps: float = 3000,
) -> list[Frame]:
    if not rows:
        return []
    last = rows[-1][0]

    def on_stride(t: float) -> bool:
        return abs(t / stride_ps - round(t / stride_ps)) < 1e-6

    out: list[Frame] = []
    for target in targets:
        value = float(target)
        count, previous = 0, -1e9
        for t, cv in rows:
            if not on_stride(t) or t > last - 2 * stride_ps:
                continue
            if value - tol <= cv <= value + tol and t - previous >= min_sep_ps and count < nper:
                out.append(Frame(target, int(t), cv))
                count, previous = count + 1, t
    # the first frame on the stride wins until a larger one comes: a torsion can be negative throughout
    best_t, best = max(((t, cv) for t, cv in rows if on_stride(t)), key=lambda row: row[1], default=(0.0, 0.0))
    out.append(Frame("max", int(best_t), best))
    return out
