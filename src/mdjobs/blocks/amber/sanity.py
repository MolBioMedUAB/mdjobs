"""Per-stage checks of run_MD.sh: box blow-up message, NaN / vlimit, overflowed fields (****) and the density window."""

from __future__ import annotations

import math
import re

BOX_MESSAGE = "Periodic box dimensions have changed too much"
OVERFLOW = "****"
_NUMERICAL = re.compile(r"[^A-Za-z]NaN[^A-Za-z]|vlimit exceeded")
# pmemd prints the step count of the averages block in a field too narrow for long stages: not a blow-up
_WIDE_STEP_COUNT = re.compile(r"\s*A V E R A G E S +O V E R +\*+ +S T E P S\s*")


def numerical_problem(out_text: str) -> bool:
    return any(_NUMERICAL.search(line) for line in out_text.splitlines() if "MC Barostat" not in line)


def overflow_lines(out_text: str) -> list[tuple[int, str]]:
    return [
        (i, line)
        for i, line in enumerate(out_text.splitlines(), 1)
        if OVERFLOW in line and not line.startswith("|") and not _WIDE_STEP_COUNT.fullmatch(line)
    ]


def density_range(out_text: str) -> tuple[float, float] | None:
    """min and max of the per-step Density values. The AVERAGES block is not used: it hides blow-ups."""
    values = []
    for line in out_text.splitlines():
        if "A V E R A G E S" in line:
            break
        if "Density" in line:
            try:
                value = float(line.split()[-1])
            except ValueError:
                value = 0.0  # as awk's $NF+0
            values.append(value if math.isfinite(value) else 0.0)  # a NaN density is outside every window
    return (min(values), max(values)) if values else None


def check(
    name: str, out_text: str, check_density: bool, density_min: float, density_max: float
) -> tuple[str | None, str | None]:
    """(error, info). A stage whose box or energies blew up must not be marked done."""
    overflowed = overflow_lines(out_text)
    if overflowed:
        number, line = overflowed[0]
        return (
            f"{name}: {len(overflowed)} lines of {name}.out contain overflowed fields (****): the box or the energies blew up "
            f"(first one: {number}:{line[:70]}). Not marked as done; the restart was renamed {name}.rst7.FAILED. "
            "sanity.enabled: false overrides.",
            None,
        )
    if not check_density:
        return None, None
    found = density_range(out_text)
    if found is None:
        return None, None
    low, high = found
    info = f"{name}: density over the run, min/max {low:g} {high:g} g/cc"
    if low >= density_min and high <= density_max:
        return None, info
    return (
        f"{name}: density left the window {density_min:g}-{density_max:g} g/cc (min/max {low:g} {high:g}): the box is not stable. "
        f"Not marked as done; the restart was renamed {name}.rst7.FAILED. Adjust sanity.density_min/density_max or "
        "sanity.enabled: false to override.",
        info,
    )
