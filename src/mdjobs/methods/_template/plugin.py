"""The `_template` method plugin: a toy method on the mock engine. Copy it with `mdjobs dev new-method`."""

from __future__ import annotations

from pathlib import Path

from mdjobs.blocks.tokens import render_tokens
from mdjobs.core.jobdir import load_resolved, stage_status
from mdjobs.core.plugin import Issue, MethodPlugin, OutputSpec, Progress, error, progress_from_status, warn
from mdjobs.core.state import StateHandle

from .config import ToyConfig
from .stages import build_stages

TEMPLATES = Path(__file__).parent / "templates"


class ToyPlugin(MethodPlugin):
    name = "_template"
    engines = {"mock"}
    config_model = ToyConfig
    config_key = "toy"
    version = "0.1"

    def validate(self, job, machine) -> list[Issue]:
        issues = []
        if not Path(job.system.input).is_file():
            issues.append(error("file-missing", f"input file {job.system.input} does not exist", "system.input"))
        # kind-begin: segmented
        if job.toy.seg_units > job.toy.prod_units:
            issues.append(
                warn(
                    "seg-longer-than-prod",
                    "seg_units is longer than prod_units; one segment of seg_units will run",
                    "toy.seg_units",
                )
            )
        # kind-end: segmented
        return issues

    def stages(self, job):
        return build_stages(job)

    def identity(self, job) -> dict:
        t = job.toy
        return {
            "fields": {
                "replica": job.replica,
                "seed_label": t.seed_label,
                "steps_per_unit": t.steps_per_unit,
                "equil_steps": t.equil_steps,
                "seg_units": t.seg_units,  # kind:segmented
            },
            "files": [str(job.system.input)],
        }

    def outputs(self, job) -> OutputSpec:
        return OutputSpec(
            restart=["*.done", "*.out", "*.ckpt", "variant.txt", "generated.in", "state.json"],
            results=["*.out", "variant.txt", "generated.in"],
            exclude=["probe_*.out"],
            inputs=["inputs/*", "job.resolved.yaml"],
        )

    def build(self, job, workdir: Path) -> None:
        t = job.toy
        tokens = {
            "METHOD": self.name,
            "VERSION": self.version,
            "SEED_LABEL": t.seed_label,
            "STEPS_PER_UNIT": t.steps_per_unit,
            "EQUIL_STEPS": t.equil_steps,
        }
        out = workdir / "inputs"
        out.mkdir(parents=True, exist_ok=True)
        for tpl in sorted(TEMPLATES.glob("*.in")):
            (out / tpl.name).write_text(render_tokens(tpl.read_text(), tokens, tpl.name))

    def progress(self, workdir) -> Progress:
        workdir = Path(workdir)
        rj = load_resolved(workdir)
        verdicts = {k: v["verdict"] for k, v in StateHandle(workdir / "state.json").data["verdicts"].items()}
        p = progress_from_status(stage_status(workdir), verdicts)
        # kind-begin: segmented
        from mdjobs.core.jobdir import make_context

        from .stages import prod_stage

        simulated = prod_stage(rj.job).simulated(make_context(rj))  # what really ran, not what was asked for
        p.done, p.total, p.unit = simulated, rj.job.toy.prod_units, "units"
        # kind-end: segmented
        return p
