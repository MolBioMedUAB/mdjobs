"""The `gamd` method: equilibration, stabilization gate, GaMD equilibration and production with pmemd (port of gamd_pipeline/)."""

from __future__ import annotations

from pathlib import Path

from mdjobs.blocks.amber import job as amber
from mdjobs.core.plugin import Issue, MethodPlugin, OutputSpec, Progress

from .config import GamdMethodConfig
from .stages import build_stages


class GamdPlugin(MethodPlugin):
    name = "gamd"
    engines = {"amber"}
    config_model = GamdMethodConfig
    version = "1.0"

    def validate(self, job, machine) -> list[Issue]:
        return amber.validate(job) + amber.validate_gamd(self, job)

    def build(self, job, workdir: Path) -> None:
        amber.build_inputs(job, workdir)

    def stages(self, job):
        return build_stages(job)

    def external_inputs(self, job) -> list[Path]:
        return amber.external_inputs(job)

    def identity(self, job) -> dict:
        return amber.identity(job)

    def outputs(self, job) -> OutputSpec:
        spec = amber.outputs(job)
        spec.restart.append("*.gamd.log")  # the reweighting data of every GaMD stage
        return spec

    def progress(self, workdir) -> Progress:
        return amber.progress(self, workdir)

    def cli(self):
        from .analysis import app

        return app
