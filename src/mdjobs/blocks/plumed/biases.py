"""Bias, output and control lines."""

from __future__ import annotations

from collections.abc import Sequence


def opes_explore(
    args: Sequence[str],
    *,
    pace: int,
    barrier: float,
    temperature: float,
    sigma_min: float,
    state_stride: int,
    restart: bool,
) -> str:
    """OPES_METAD_EXPLORE with adaptive sigma; kernels in Kernels.data, restartable state in State.data."""
    minima = ",".join([str(float(sigma_min))] * len(args))
    return (
        f"opes: OPES_METAD_EXPLORE ARG={','.join(args)} PACE={pace} BARRIER={float(barrier)} TEMP={float(temperature)} "
        f"SIGMA=ADAPTIVE SIGMA_MIN={minima} FILE=Kernels.data STATE_WFILE=State.data STATE_WSTRIDE={state_stride}"
        + (" STATE_RFILE=State.data" if restart else "")
    )


def opes(
    args: Sequence[str],
    *,
    explore: bool,
    pace: int,
    barrier: float,
    temperature: float,
    sigma: Sequence[float] | None,
    sigma_min: Sequence[float] | None,
    state_stride: int,
    restart: bool,
) -> str:
    """OPES_METAD or OPES_METAD_EXPLORE, labelled `opes`, with the files of opes_explore."""
    line = f"opes: {'OPES_METAD_EXPLORE' if explore else 'OPES_METAD'} ARG={','.join(args)} PACE={pace} "
    line += f"BARRIER={float(barrier)} TEMP={float(temperature)} "
    line += "SIGMA=" + (",".join(str(float(v)) for v in sigma) if sigma else "ADAPTIVE")
    if sigma_min:
        line += " SIGMA_MIN=" + ",".join(str(float(v)) for v in sigma_min)
    line += f" FILE=Kernels.data STATE_WFILE=State.data STATE_WSTRIDE={state_stride}"
    return line + (" STATE_RFILE=State.data" if restart else "")


def wall(label: str, side: str, arg: str, at: float, kappa: float, exp: int | None) -> str:
    kind = "UPPER_WALLS" if side == "upper" else "LOWER_WALLS"
    return f"{label}: {kind} ARG={arg} AT={float(at)} KAPPA={float(kappa)}" + (f" EXP={exp}" if exp else "")


def restraint(label: str, arg: str, at: float, kappa: float) -> str:
    return f"{label}: RESTRAINT ARG={arg} AT={float(at)} KAPPA={float(kappa)}"


def metad(
    args: Sequence[str],
    *,
    sigma: Sequence[float],
    height: float,
    pace: int,
    biasfactor: float,
    temperature: float,
) -> str:
    """Well-tempered METAD, labelled `metad`; the hills go to HILLS (read back after a RESTART line)."""
    widths = ",".join(str(float(v)) for v in sigma)
    return (
        f"metad: METAD ARG={','.join(args)} SIGMA={widths} HEIGHT={float(height)} PACE={pace} "
        f"BIASFACTOR={float(biasfactor)} TEMP={float(temperature)} FILE=HILLS"
    )


def moving_restraint(label: str, arg: str, schedule: Sequence[tuple[int, float, float]]) -> str:
    """MOVINGRESTRAINT through the (step, at, kappa) points."""
    points = " ".join(f"STEP{i}={s} AT{i}={float(a)} KAPPA{i}={float(k)}" for i, (s, a, k) in enumerate(schedule))
    return f"{label}: MOVINGRESTRAINT ARG={arg} {points}"


def print_line(stride: int, args: Sequence[str], file: str) -> str:
    return f"PRINT STRIDE={stride} ARG={','.join(args)} FILE={file}"


def flush(stride: int) -> str:
    return f"FLUSH STRIDE={stride}"
