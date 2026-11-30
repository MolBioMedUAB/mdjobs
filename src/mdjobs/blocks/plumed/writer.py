"""Assemble a plumed.dat."""

from __future__ import annotations

from collections.abc import Sequence


def document(lines: Sequence[str], restart: bool = False) -> str:
    return "\n".join((["RESTART"] if restart else []) + list(lines)) + "\n"
