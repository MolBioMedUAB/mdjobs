"""The `cmd` method: conventional MD with pmemd (equilibration, 2 fs unrestrained stage, gate). The 4 fs 08_Long stage: M7."""

from __future__ import annotations

from pathlib import Path

from mdjobs.blocks.amber import job as amber
from mdjobs.core.plugin import Issue, MethodPlugin, OutputSpec, Progress, warn

from .config import CmdConfig
from .stages import build_stages


class CmdPlugin(MethodPlugin):
    name = "cmd"
    engines = {"amber"}
    config_model = CmdConfig
    version = "1.0"

    def validate(self, job, machine) -> list[Issue]:
        issues = amber.validate(job)
        if job.md.barostat == "mc":
            issues.append(
                warn(
                    "mc-barostat",
                    "the Monte Carlo barostat differs from the project decision (Berendsen for every protocol)",
                    "md.barostat",
                )
            )
        return issues

    def build(self, job, workdir: Path) -> None:
        amber.build_inputs(job, workdir)

    def stages(self, job):
        return build_stages(job)

    def identity(self, job) -> dict:
        return amber.identity(job)

    def outputs(self, job) -> OutputSpec:
        return amber.outputs(job)

    def progress(self, workdir) -> Progress:
        return amber.progress(self, workdir)
