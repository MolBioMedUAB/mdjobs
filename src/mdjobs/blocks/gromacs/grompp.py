"""The legacy grompp warning policy: run with -maxwarn 999, then accept only the allowed warnings plus `maxwarn` others."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

NAMED_WARNINGS = {"net_charge": "Ewald electrostatics in a system with net charge"}
_WARNING = re.compile(r"^WARNING [0-9]", re.M)
_SHOWN = re.compile(r"^(NOTE|WARNING) [0-9]+|net charge|non-zero total charge")


@dataclass(frozen=True)
class Verdict:
    ok: bool
    warnings: int
    accepted: int
    named: int  # how many of the accepted ones are named (known) warnings
    shown: list[str]  # lines worth printing


def check(text: str, allowed: Sequence[str], maxwarn: int) -> Verdict:
    warnings = len(_WARNING.findall(text))
    named = 0
    for name in allowed:
        needle = NAMED_WARNINGS[name]
        named += sum(needle in line for line in text.splitlines())
    accepted = maxwarn + named
    shown = [line for line in text.splitlines() if _SHOWN.search(line)][:12]
    return Verdict(warnings <= accepted, warnings, accepted, named, shown)
