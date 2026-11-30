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


def print_line(stride: int, args: Sequence[str], file: str) -> str:
    return f"PRINT STRIDE={stride} ARG={','.join(args)} FILE={file}"


def flush(stride: int) -> str:
    return f"FLUSH STRIDE={stride}"
