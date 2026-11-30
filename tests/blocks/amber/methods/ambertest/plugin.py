"""A test-only method that composes the Amber blocks (equilibration chain + GaMD) so that they run through the real runner.
The user-facing `cmd` and `gamd` methods arrive with M2."""

from __future__ import annotations

from pathlib import Path

from mdjobs.blocks.amber import boost, equilibration, render, topology
from mdjobs.blocks.amber.config import AmberSystem, GamdConfig, GateConfig, MDConfig, SanityConfig
from mdjobs.blocks.amber.stage import AmberChain
from mdjobs.core.config import JobModel
from mdjobs.core.plugin import MethodPlugin, OutputSpec


class AmberTestConfig(JobModel):
    system: AmberSystem
    md: MDConfig = MDConfig()
    sanity: SanityConfig = SanityConfig()
    gate: GateConfig = GateConfig()
    gamd: GamdConfig | None = GamdConfig()


def chain(job) -> AmberChain:
    return AmberChain(
        job.system.type, job.system.prmtop, job.system.inpcrd, job.replica, job.md, job.sanity, job.gate, job.gamd
    )


class AmberTestPlugin(MethodPlugin):
    name = "ambertest"
    engines = {"amber"}
    config_model = AmberTestConfig
    version = "0"

    def stages(self, job):
        c = chain(job)
        return equilibration.equilibration_chain(c) + (boost.gamd_stages(c) if job.gamd else [])

    def identity(self, job):
        return {
            "fields": {"replica": job.replica, "type": job.system.type},
            "files": [str(job.system.prmtop), str(job.system.inpcrd)],
        }

    def outputs(self, job):
        return OutputSpec(
            restart=["*.done", "*.rst7", "*.out", "*.gamd-restart.dat", "state.json"], results=["*.nc", "*.gamd.log"]
        )

    def build(self, job, workdir: Path):
        top = topology.read_parm7(job.system.prmtop)
        nsolute = topology.detect_nsolute(top) if job.system.nsolute == "auto" else job.system.nsolute
        md, system = job.md, job.system
        spec = render.RenderSpec(
            system.type,
            system.protein_residues,
            system.het_residues,
            nsolute,
            md.temp_k,
            md.cut_a,
            md.barostat,
            md.prod_ns,
            md.traj_ps,
        )
        render.render_inputs(spec, workdir / "inputs")
        if job.gamd:
            boost.write_gamd_inputs(workdir / "inputs", top.natom, md.traj_ps, job.gamd)
