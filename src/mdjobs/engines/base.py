"""Engine adapters (CLAUDE.md §3.3). A method never builds engine command lines by hand: it asks the adapter.

An adapter provides: the capability name used in machines.yaml, availability (no engine call), preflight (inside the job only),
the EngineCall for one operation, the environment, wall-time detection and energy parsing. Its mock lives in tests/mocks/.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from ..core.proc import EngineCall, ProcResult

if TYPE_CHECKING:  # pragma: no cover
    from ..core.plugin import Issue
    from ..core.stages import StageContext


class EngineAdapter:
    name: ClassVar[str]  # key in machines.yaml `engines:` and in MethodPlugin.engines (mock) or its base engine
    capability: ClassVar[str]  # capability name checked against the machine (amber, gromacs_plumed, ...)

    def __init__(self, machine: Any):
        self.machine = machine

    def available(self) -> "list[Issue]":
        """Static checks on the machine entry only (no engine call): is the engine configured, is a needed key missing."""
        return []

    def preflight(self, ctx: "StageContext") -> None:
        """Probe the engine. Runs ONLY inside `mdjobs run` (e.g. `gmx --version`, the GLIBCXX retry). Raise MdjobsError on failure."""

    def call(self, op: str, params: dict[str, Any], ctx: "StageContext") -> EngineCall:
        """The command for one operation of this engine."""
        raise NotImplementedError

    def env(self) -> dict[str, str]:
        """Extra environment for every call."""
        return {}

    def wall_time_stop(self, result: ProcResult, ctx: "StageContext") -> bool:
        """True when the call ended because the wall-time budget (-maxh) was reached and a checkpoint was written."""
        return False

    def parse_energies(self, path: str) -> Any:
        """Energy series of an output file, for sanity checks and the gate. Implemented by the real adapters (M1/M3)."""
        raise NotImplementedError(f"{self.name}: parse_energies is not implemented")
