"""The `cmd` method: conventional MD with pmemd (equilibration, 2 fs unrestrained stage, gate, 4 fs HMR production)."""

from __future__ import annotations

import math
from pathlib import Path

from mdjobs.blocks.amber import job as amber
from mdjobs.blocks.amber import render, topology
from mdjobs.blocks.amber.long import HMR_RECORD, LONG_STAGE, hmr_changed, long_started
from mdjobs.blocks.amber.namelist import number
from mdjobs.blocks.tokens import render_tokens
from mdjobs.core.errors import ConfigError
from mdjobs.core.plugin import Issue, MethodPlugin, OutputSpec, Progress, error, warn

from .config import CmdConfig
from .stages import build_stages

TEMPLATES = Path(__file__).parent / "templates"


def render_long(job, outdir: Path) -> None:
    """inputs/08_Long.in with the same tokens as the 07 inputs; step counts from the template's own dt."""
    name = f"{LONG_STAGE}.in"
    template = (TEMPLATES / job.system.type / name).read_text()
    dt = number(template, "dt", name)
    values = render.tokens(amber.render_spec(job, 1), dt)  # the 08 template uses no solute mask
    values |= {
        "@LONG_NS@": str(job.long.ns),
        "@NSTLIM_LONG@": str(job.long.ns * int(1000 / dt + 1e-6)),
        "@NTWX_LONG@": str(int(round(job.md.traj_ps / dt))),
    }
    (outdir / name).write_text(render_tokens(template, values, name))


def _check_prod_after_long(job) -> list[Issue]:
    """New 07 segments after 08_Long started would branch off data that nothing continues."""
    if not long_started(job.workdir):
        return []
    wanted = math.ceil(job.md.prod_ns / job.md.seg_ns)
    done = len(list(job.workdir.glob(f"{render.PROD_STAGE}_[0-9][0-9][0-9].done")))
    if wanted <= done:
        return []
    return [
        error(
            "prod-after-long",
            f"md.prod_ns asks for {wanted} 07 segments, {done} exist and {LONG_STAGE} has already started in {job.workdir}",
            "md.prod_ns",
            "extend long.ns instead, or use a new workdir",
        )
    ]


def _check_hmr(job, moved_aside: bool) -> list[Issue]:
    long = job.long
    if long.prmtop_hmr is None:
        return [
            error(
                "long-hmr-missing",
                "long.enabled needs the hydrogen-mass-repartitioned topology",
                "long.prmtop_hmr",
                "give long.prmtop_hmr, or long.enabled: false",
            )
        ]
    if not long.prmtop_hmr.is_file():
        return [error("file-missing", f"{long.prmtop_hmr} does not exist", "long.prmtop_hmr")]
    issues = []
    try:
        hmr = topology.read_parm7(long.prmtop_hmr)
        base = topology.read_parm7(job.system.prmtop) if job.system.prmtop.is_file() else None
    except ConfigError as e:
        return [error("topology", str(e), "long.prmtop_hmr")]
    if base and (hmr.natom, hmr.labels) != (base.natom, base.labels):
        issues.append(
            error(
                "hmr-mismatch",
                f"{long.prmtop_hmr.name} has other atoms or residues than {job.system.prmtop.name}",
                "long.prmtop_hmr",
            )
        )
    masses = topology.read_masses(long.prmtop_hmr)
    if masses and not any(2.5 < m < 4.0 for m in masses):  # repartitioned hydrogens weigh about 3 amu
        issues.append(
            warn(
                "hmr-not-repartitioned",
                f"{long.prmtop_hmr.name} has no hydrogen of about 3 amu: it does not look repartitioned, and 08_Long runs at 4 fs",
                "long.prmtop_hmr",
            )
        )
    if not moved_aside and hmr_changed(job.workdir, long.prmtop_hmr):
        issues.append(
            error(
                "hmr-changed",
                f"{LONG_STAGE} was already started in {job.workdir} with another HMR topology",
                "long.prmtop_hmr",
                "restore it, or use a new workdir",
            )
        )
    return issues


class CmdPlugin(MethodPlugin):
    name = "cmd"
    engines = {"amber"}
    config_model = CmdConfig
    version = "1.1"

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
        # a run of another identity in the workdir is refused or moved aside by build: its progress does not count
        moved_aside = amber.other_identity(self, job.workdir, job)
        if not moved_aside:
            issues += _check_prod_after_long(job)
        if job.long.enabled:
            issues += _check_hmr(job, moved_aside)
            if job.system.type == "membrane":
                issues.append(
                    warn(
                        "long-membrane-unvalidated",
                        f"the membrane {LONG_STAGE}.in has never run on a real engine: smoke-run it first",
                        "long",
                    )
                )
        return issues

    def build(self, job, workdir: Path) -> None:
        amber.build_inputs(job, workdir)
        if job.long.enabled:
            render_long(job, workdir / "inputs")

    def stages(self, job):
        return build_stages(job)

    def external_inputs(self, job) -> list[Path]:
        hmr = [job.long.prmtop_hmr] if job.long.enabled and job.long.prmtop_hmr is not None else []
        return amber.external_inputs(job) + hmr

    def identity(self, job) -> dict:
        return amber.identity(job)

    def outputs(self, job) -> OutputSpec:
        spec = amber.outputs(job)
        spec.restart.append(HMR_RECORD)
        return spec

    def progress(self, workdir) -> Progress:
        return amber.progress(self, workdir)
