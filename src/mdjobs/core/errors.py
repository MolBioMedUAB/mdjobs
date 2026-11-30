"""Exit codes of `mdjobs run` (CLAUDE.md §4) and the exceptions that carry them."""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0  # all stages finished
    ERROR = 1  # engine failure, sanity failure, missing file
    CONFIG_REFUSED = 2  # identity changed, invalid job
    GATE_STOP = 3  # a CheckStage verdict stopped the run (Amber stabilization gate)
    WALLTIME = 4  # wall-time budget reached, checkpoint written, resubmit to continue


class MdjobsError(Exception):
    """An error that is reported as a message (no traceback) and maps to an exit code."""

    exit_code: int = ExitCode.ERROR


class ConfigError(MdjobsError):
    """The job or machine configuration is invalid or refused."""

    exit_code = ExitCode.CONFIG_REFUSED


class RegistryError(ConfigError):
    """A method plugin is missing, malformed or duplicated."""


class EngineCallOutsideRun(MdjobsError):
    """An external command was started outside `mdjobs run` (CLAUDE.md rule 4)."""

    exit_code = ExitCode.ERROR
