"""Stabilization check of the 07 stage (port of gamd_pipeline/scripts/check_equil.py: same maths, same table) and the gate stage.

Tests system-level stabilization only (energy, box volume, density, thermostat), not protein conformation or membrane thickness."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path

from ...core import log
from ...core.plugin import CheckStage, Extend, Pass, StageContext, Stop
from ...core.state import atomic_write_text
from ...engines.amber import read_out
from .render import PROD_STAGE

TOL_REL = {
    "EPtot": 5e-4,
    "VOLUME": 1e-3,
    "Density": 1e-3,
}  # practical tolerance on the relative drift across the window
TOL_ABS_TEMP = 0.5
T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 10: 2.228, 12: 2.179}
PASS, FAIL, NOT_EVALUABLE = 0, 1, 2
CHECK_FILE = f"{PROD_STAGE}.equil_check.txt"


class Unreadable(Exception):
    """A .out file has no per-step blocks. The legacy script ended with exit status 1 here, i.e. it counted as FAIL."""


def load_series(files: list[str | Path]) -> list[list[float]]:
    """Concatenate segment outputs; when the time column restarts in a file, the axis is continued."""
    rows: list[list[float]] = []
    last, offset = None, 0.0
    for f in files:
        r = read_out(f)
        if not r:
            raise Unreadable(
                f"{Path(f).name}: no per-step blocks with EPtot/VOLUME/Density found (is it a pmemd .out of an NPT run with ntpr>0?)"
            )
        if last is not None and r[0][0] <= last:
            offset = last - r[0][0] + (r[1][0] - r[0][0] if len(r) > 1 else 0)
        rows += [[x[0] + offset] + x[1:] for x in r]
        last = rows[-1][0]
    return rows


def _ols(x: list[float], y: list[float]) -> tuple[float, float]:
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True))
    slope = sxy / sxx
    res = sum((yy - (my + slope * (xx - mx))) ** 2 for xx, yy in zip(x, y, strict=True))
    return slope, math.sqrt(res / (n - 2) / sxx) if n > 2 else float("nan")


def evaluate(
    rows, window_ns: float = 75.0, blocks: int = 6, temp: float = 310.0, end_ns: float | None = None
) -> tuple[int, str]:
    """(PASS | FAIL | NOT_EVALUABLE, text). The text is the legacy table (or the reason it could not be evaluated)."""
    dts = sorted(rows[i + 1][0] - rows[i][0] for i in range(min(len(rows) - 1, 200)))
    dt0 = dts[len(dts) // 2] if dts else 0.0
    t0 = rows[0][0] - dt0  # the first sample is one output interval after the start
    tend = (end_ns * 1000.0 + t0) if end_ns else rows[-1][0]
    width = window_ns * 1000.0
    if tend - t0 < width - 1e-6:
        return NOT_EVALUABLE, f"not enough data: {(tend - t0) / 1000:.1f} ns available, window {window_ns} ns"
    window = [r for r in rows if tend - width < r[0] <= tend]
    edges = [tend - width + i * width / blocks for i in range(blocks + 1)]
    tcrit = T975.get(blocks - 2, 2.776)
    lines = [
        f"stabilization check: window {(tend - width - t0) / 1000:.1f}-{(tend - t0) / 1000:.1f} ns of "
        f"{(rows[-1][0] - t0) / 1000:.1f} ns, {len(window)} samples, {blocks} blocks of {window_ns / blocks:.1f} ns",
        f"{'observable':9s} {'mean':>14s} {'drift/window':>14s} {'rel.drift':>10s} {'+-2.8 SE':>11s}  verdict",
    ]
    all_ok = True
    for column, name in zip((1, 2, 3, 4), ["TEMP", "EPtot", "VOLUME", "Density"], strict=True):
        means, times = [], []
        for i in range(blocks):
            values = [r[column] for r in window if edges[i] < r[0] <= edges[i + 1]]
            if not values:
                return NOT_EVALUABLE, "empty block: output interval too coarse for the window"
            means.append(sum(values) / len(values))
            times.append(0.5 * (edges[i] + edges[i + 1]) / 1000.0)
        slope, se = _ols(times, means)
        drift = slope * window_ns
        sed = tcrit * se * window_ns
        mean = sum(r[column] for r in window) / len(window)
        rel = abs(drift) / abs(mean)
        significant = abs(drift) > sed
        small = (abs(drift) <= TOL_ABS_TEMP) if name == "TEMP" else (rel <= TOL_REL[name])
        ok = (not significant) or small
        if name == "TEMP" and abs(mean - temp) > 1.0:
            ok = False
        all_ok &= ok
        if not significant:
            why = "ok: drift not significant"
        else:
            why = "ok: significant but small" if small else "FAIL: significant drift above tolerance"
        if name == "TEMP" and abs(mean - temp) > 1.0:
            why = f"FAIL: mean differs from target {temp} K by more than 1 K"
        lines.append(f"{name:9s} {mean:14.4f} {drift:14.4f} {100 * rel:9.4f}% {sed:11.4f}  {why}")
    lines.append("RESULT: " + ("PASS" if all_ok else "FAIL") + " (system-level observables only)")
    return (PASS if all_ok else FAIL), "\n".join(lines)


# --------------------------------------------------------------------------------------------- the stage
def finished_segments(ctx: StageContext) -> list[str]:
    return sorted(p.name[: -len(".done")] for p in ctx.workdir.glob(f"{PROD_STAGE}_[0-9][0-9][0-9].done"))


def data_digest(ctx: StageContext) -> str:
    """Names and content of the data the gate evaluates, so that a segment that was run again is gated again."""
    digest = hashlib.sha256()
    for name in finished_segments(ctx):
        out = ctx.path(f"{name}.out")
        digest.update(f"{name}:".encode())
        digest.update(hashlib.sha256(out.read_bytes()).digest() if out.is_file() else b"missing")
    return digest.hexdigest()[:16]


def gate_stage(chain, extend_stage) -> CheckStage:
    """The legacy gate loop as a CheckStage. `extend_stage(total_ns)` builds the production stage with a longer total."""
    gate, md = chain.gate, chain.md

    def check(ctx: StageContext):
        if ctx.smoke:
            return Pass("skipped (smoke run)")
        if not gate.enabled:
            return Pass("disabled (gate.enabled: false)")
        # finished segments only: a segment cut off by a kill must not decide the gate (DEVIATIONS 32)
        files = [f for name in finished_segments(ctx) if (f := ctx.path(f"{name}.out")).is_file()]
        if not files:
            return Stop(f"the check could not be evaluated: no finished {PROD_STAGE}_NNN.out files")
        try:
            code, text = evaluate(load_series(files), gate.window_ns, gate.blocks, md.temp_k)
        except Unreadable as e:
            code, text = FAIL, str(e)
        else:
            if code != NOT_EVALUABLE:
                atomic_write_text(ctx.path(CHECK_FILE), text + "\n")
        for line in text.splitlines():
            log.gate(line)
        if code == PASS:
            return Pass(CHECK_FILE)
        if code == NOT_EVALUABLE:
            return Stop(f"the check could not be evaluated: {text} (not enough data or unreadable .out files)")
        # legacy arithmetic: every finished segment counts as a full one
        have = len(finished_segments(ctx))
        target = max(have * md.seg_ns, md.prod_ns)
        if target + md.seg_ns - md.prod_ns <= gate.extend_ns:
            return Extend(
                f"FAILED: extending {PROD_STAGE} by {md.seg_ns} ns (allowed extra: {gate.extend_ns} ns)",
                [extend_stage(target + md.seg_ns)],
            )
        return Stop(
            f"the system is not stabilized (see {CHECK_FILE}). The following stages were NOT started. Options: a longer md.prod_ns "
            "(continues from the last segment), gate.extend_ns to extend automatically, or gate.enabled: false to override."
        )

    def fingerprint(ctx: StageContext) -> str:
        return (
            f"{gate.enabled}|{gate.window_ns}|{gate.blocks}|{gate.extend_ns}|{md.temp_k}|{md.prod_ns}|{md.seg_ns}|"
            f"{len(finished_segments(ctx))}|{data_digest(ctx)}|{ctx.smoke}"
        )

    return CheckStage(name="07_gate", check=check, fingerprint=fingerprint)
