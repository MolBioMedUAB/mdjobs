"""The mock engine adapter: drives tests/mocks/mock_engine.py (or any command that speaks the same CLI).

It exists so that the generic runner, the template method and the conformance suite run without a real MD engine.
Only machines that list `engines.mock.cmd` (test machines) have the `mock` capability.
"""

from __future__ import annotations

import sys
from typing import Any

from ..core.plugin import Issue, error
from ..core.proc import EngineCall, ProcResult, split_command
from .base import EngineAdapter

WALLTIME_MARKER = "mock: Run time exceeded"


class MockAdapter(EngineAdapter):
    name = "mock"
    capability = "mock"

    def available(self) -> list[Issue]:
        if not self.machine.engines.mock:
            return [
                error(
                    "engine-missing",
                    "machine has no engines.mock entry",
                    "engines.mock.cmd",
                    "the mock engine exists for test machines only",
                )
            ]
        return []

    def _cmd(self) -> list[str]:
        from ..core.machines import REPO_ROOT

        return split_command(self.machine.engines.mock.cmd, python=sys.executable, repo=str(REPO_ROOT))

    def call(self, op: str, params: dict[str, Any], ctx) -> EngineCall:
        """op: run | ckrun | probe. params become `--key value` pairs (a True value is a bare flag, None/False are dropped)."""
        argv = self._cmd() + [op]
        for k, v in params.items():
            if v is None or v is False:
                continue
            argv.append("--" + k.replace("_", "-"))
            if v is not True:
                argv.append(str(v))
        label = str(params.get("label", op))
        return EngineCall(argv=argv, stdout=f"{label}.log", label=label)

    def wall_time_stop(self, result: ProcResult, ctx) -> bool:
        return WALLTIME_MARKER in result.new_output()
