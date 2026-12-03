"""What the Amber methods (cmd, gamd) share: the job blocks, validate, build, identity, outputs and progress.

validate and build never start an engine. The identity is the legacy run_config.txt set (CLAUDE.md §6) plus dens_chunks and
chunked_stages, whose change would silently restart the density chain from another restart (M1 review)."""

from __future__ import annotations

from pathlib import Path

import yaml

from ...core import identity as ident
from ...core import log
from ...core.config import JobModel
from ...core.errors import ConfigError
from ...core.jobdir import RESOLVED_FILE, load_resolved, make_context, stage_status
from ...core.plugin import Issue, OutputSpec, Progress, error, progress_from_status, warn
from ...core.state import StateHandle
from ..tokens import render_tokens
from . import boost, render, topology
from .config import AmberSystem, GamdConfig, GateConfig, MDConfig, SanityConfig
from .long import long_stage
from .namelist import number
from .segments import prod_stage
from .stage import AmberChain

GAMD_FIXED_KEYS = ("mode", "sigma0p", "sigma0d", "ie", "cmd_aves", "eb_aves", "prep_aves", "ensemble")


class AmberJobConfig(JobModel):
    """The blocks every Amber method has."""

    system: AmberSystem
    md: MDConfig = MDConfig()
    sanity: SanityConfig = SanityConfig()
    gate: GateConfig = GateConfig()


def chain(job, gamd: GamdConfig | None = None) -> AmberChain:
    return AmberChain(
        system_type=job.system.type,
        prmtop=job.system.prmtop,
        inpcrd=job.system.inpcrd,
        replica=job.replica,
        md=job.md,
        sanity=job.sanity,
        gate=job.gate,
        gamd=gamd,
    )


def nsolute(job, top: topology.Topology) -> int:
    return topology.detect_nsolute(top) if job.system.nsolute == "auto" else job.system.nsolute


def render_spec(job, solute: int) -> render.RenderSpec:
    system, md = job.system, job.md
    return render.RenderSpec(
        system_type=system.type,
        protein_residues=system.protein_residues,
        het_residues=system.het_residues,
        nsolute=solute,
        temp_k=md.temp_k,
        cut_a=md.cut_a,
        barostat=md.barostat,
        prod_ns=md.prod_ns,
        traj_ps=md.traj_ps,
    )


# --------------------------------------------------------------------------------------------- validate
def _check_topology(job) -> tuple[list[Issue], topology.Topology | None, int | None]:
    issues: list[Issue] = []
    for key, path in (("system.prmtop", job.system.prmtop), ("system.inpcrd", job.system.inpcrd)):
        if not path.is_file():
            issues.append(error("file-missing", f"{path} does not exist", key))
    if not job.system.prmtop.is_file():
        return issues, None, None
    try:
        top = topology.read_parm7(job.system.prmtop)
        solute = nsolute(job, top)
    except ConfigError as e:
        issues.append(error("topology", str(e), "system.prmtop"))
        return issues, None, None
    if not 1 <= solute <= top.nres:
        issues.append(error("nsolute-range", f"nsolute {solute} is outside 1-{top.nres}", "system.nsolute"))
    lines, ok = topology.check_ranges(top, job.system.protein_residues, job.system.het_residues)
    for line in lines:
        log.info(line)  # the residues at the edges of the ranges (legacy topo_info --check)
    if not ok:
        issues.append(
            error(
                "range-outside-solute",
                f"a residue range is outside the solute (1-{top.n_solute}): {'; '.join(x for x in lines if 'outside' in x)}",
                "system.protein_residues / system.het_residues",
            )
        )
    return issues, top, solute


def validate(job) -> list[Issue]:
    """Checks common to every Amber method."""
    issues, _, _ = _check_topology(job)
    md, gate, sanity = job.md, job.gate, job.sanity
    if gate.enabled and gate.window_ns > md.prod_ns + gate.extend_ns:
        issues.append(
            error(
                "gate-window",
                f"gate.window_ns ({gate.window_ns:g}) is longer than md.prod_ns + gate.extend_ns ({md.prod_ns + gate.extend_ns})",
                "gate.window_ns",
                "the gate could never be evaluated: shorten the window, run longer, or set gate.enabled: false",
            )
        )
    elif gate.enabled and gate.window_ns > md.prod_ns:
        issues.append(
            warn(
                "gate-window-extension",
                f"gate.window_ns ({gate.window_ns:g}) is longer than md.prod_ns ({md.prod_ns}): the first gate check cannot be "
                "evaluated and stops the job (exit 3); gate.extend_ns is only used after an evaluated FAIL",
                "gate.window_ns",
                "make md.prod_ns at least as long as the window",
            )
        )
    if sanity.density_min >= sanity.density_max:
        issues.append(error("density-window", "sanity.density_min must be below sanity.density_max", "sanity"))
    stages = list(render.template_names(job.system.type))
    if getattr(job, "gamd", None) is not None:
        stages += [boost.EQUIL, boost.PROD]
    for suffix in md.chunked_stages:
        if not any(name.endswith(f"_{suffix}") for name in stages):
            if md.chunked_stages != ["Density"]:  # the default simply does not apply to membrane stages
                issues.append(
                    warn("chunked-unused", f"no {job.system.type} stage ends in _{suffix}", "md.chunked_stages")
                )
    for prefix in md.cpu_stages:
        if not any(name.startswith(prefix) or prefix.startswith(name) for name in stages):
            issues.append(warn("cpu-stages-unused", f"no stage starts with '{prefix}'", "md.cpu_stages"))
    return issues


def validate_gamd(plugin, job) -> list[Issue]:
    """GaMD-specific checks, by deriving the 09/10 inputs in memory from the 07 template."""
    issues: list[Issue] = []
    if job.md.barostat == "mc":
        issues.append(
            error("gamd-mc", "md.barostat: mc is not used with GaMD (not verified)", "md.barostat", "use berendsen")
        )
    if job.gamd.start is not None and not job.gamd.start.is_file():
        issues.append(error("file-missing", f"{job.gamd.start} does not exist", "gamd.start"))
    template = (render.TEMPLATES / job.system.type / f"{render.PROD_STAGE}.in").read_text()
    spec = render_spec(job, 1)
    like = render_tokens(template, render.tokens(spec, number(template, "dt")), f"{render.PROD_STAGE}.in")
    natom = 1
    if job.system.prmtop.is_file():
        try:
            natom = topology.read_parm7(job.system.prmtop).natom
        except ConfigError:
            pass  # reported by validate()
    try:
        _derive(job, like, natom)
    except ConfigError as e:
        issues.append(error("gamd-settings", str(e), "gamd"))
    issues += _gamd_settings_unchanged(plugin, job)
    return issues


def _derive(job, like: str, natom: int) -> boost.GamdInputs:
    g = job.gamd
    return boost.derive_gamd_inputs(
        like,
        natom,
        traj_ps=job.md.traj_ps,
        mode=g.mode,
        sigma0p=g.sigma0p,
        sigma0d=g.sigma0d,
        ie=g.ie,
        cmd_aves=g.cmd_aves,
        eb_aves=g.eb_aves,
        prep_aves=g.prep_aves,
        ensemble=g.ensemble,
    )


def other_identity(plugin, workdir: Path, job) -> bool:
    """The directory holds a run of another identity: build refuses it, or (--force) moves it aside, so its state is moot."""
    old = ident.read_identity(workdir)
    if old is None:
        return False
    try:
        return bool(ident.diff_identity(old, ident.compute_identity(plugin, job)))
    except ConfigError:
        return False  # missing input files are reported by validate()


def _gamd_settings_unchanged(plugin, job) -> list[Issue]:
    """After the GaMD equilibration the boost settings are frozen: production restores its parameters."""
    workdir = job.workdir
    resolved = workdir / RESOLVED_FILE
    if not ((workdir / f"{boost.EQUIL}.done").is_file() and resolved.is_file()):
        return []
    try:
        old = yaml.safe_load(resolved.read_text())["job"]["gamd"]
    except (yaml.YAMLError, KeyError, TypeError):
        return []
    new = job.gamd.model_dump(mode="json")
    changed = [k for k in GAMD_FIXED_KEYS if k in old and old[k] != new[k]]
    if not changed or other_identity(plugin, workdir, job):
        return []
    return [
        error(
            "gamd-settings-changed",
            f"{boost.EQUIL} is already done in {workdir} with other settings ({', '.join(f'{k}: {old[k]} -> {new[k]}' for k in changed)})",
            "gamd",
            "the production would restore boost parameters computed for the old settings: restore them, or use a new workdir",
        )
    ]


# --------------------------------------------------------------------------------------------- build / identity / outputs
def build_inputs(job, workdir: Path) -> None:
    """inputs/01..07 (and, for GaMD, 09/10) rendered once, at build."""
    top = topology.read_parm7(job.system.prmtop)
    render.render_inputs(render_spec(job, nsolute(job, top)), workdir / "inputs")
    gamd = getattr(job, "gamd", None)
    if gamd is not None:
        result = boost.write_gamd_inputs(workdir / "inputs", top.natom, job.md.traj_ps, gamd)
        log.info(result.summary)
        for message in result.warnings:
            log.warn(message)


def external_inputs(job) -> list[Path]:
    """Read from where the job file points (build does not copy them)."""
    return [job.system.prmtop, job.system.inpcrd]


def identity(job) -> dict:
    system, md = job.system, job.md
    top = topology.read_parm7(system.prmtop)
    return {
        "fields": {
            "system_type": system.type,
            "prmtop": str(system.prmtop),
            "inpcrd": str(system.inpcrd),
            "protein_residues": system.protein_residues,
            "het_residues": system.het_residues,
            "nsolute": nsolute(job, top),
            "temp_k": md.temp_k,
            "cut_a": md.cut_a,
            "barostat": md.barostat,
            "traj_ps": md.traj_ps,
            "seg_ns": md.seg_ns,
            "prod_prefix": render.PROD_STAGE[:2],
            "dens_chunks": md.dens_chunks,
            "chunked_stages": md.chunked_stages,
        },
        "files": [str(system.prmtop), str(system.inpcrd)],
    }


def outputs(job) -> OutputSpec:
    """`restart` is everything a resubmission reads (done markers, restarts, 07 outputs for the gate, frozen boost parameters,
    state.json); `results` is what is kept besides. New for Amber (DEVIATIONS 10: no legacy equivalent)."""
    return OutputSpec(
        restart=[
            "*.done",
            "*.rst7",
            "*.out",
            "*.gamd-restart.dat",
            "gamd-restart.dat",
            "state.json",
            f"{render.PROD_STAGE}.equil_check.txt",
        ],
        results=["*.nc", "*.mdin", "*.log", "*.mdinfo", "coords/*"],
        inputs=["inputs/*", "job.resolved.yaml", "identity.json"],
    )


# --------------------------------------------------------------------------------------------- progress
def progress(plugin, workdir: Path) -> Progress:
    """Stage plus nanoseconds actually simulated: 07 segments, then GaMD production (from its input's time step)."""
    workdir = Path(workdir)
    rj = load_resolved(workdir)
    ctx = make_context(rj)
    status = stage_status(workdir)
    verdicts = {k: v["verdict"] for k, v in StateHandle(workdir / "state.json").data["verdicts"].items()}
    result = progress_from_status(status, verdicts)
    job = rj.job
    c = chain(job, getattr(job, "gamd", None))
    done = prod_stage(c).simulated(ctx)
    total = max(float(job.md.prod_ns), done)  # a gate extension runs longer than asked
    long = getattr(job, "long", None)
    if long is not None and long.enabled and long.prmtop_hmr is not None:
        simulated = long_stage(c, long.prmtop_hmr, long.ns).simulated(ctx)
        done += simulated
        total += max(float(long.ns), simulated)
    if c.gamd is not None:
        production = boost.gamd_stages(c)[1]
        dt = number((workdir / "inputs" / f"{boost.PROD}.in").read_text(), "dt", f"{boost.PROD}.in")
        steps = production.simulated(ctx)
        planned = sum(size for _, size in production.plan(ctx))
        done += steps * dt / 1000.0
        total += max(planned, steps) * dt / 1000.0
    result.done, result.total, result.unit = round(done, 6), round(total, 6), "ns"
    return result
