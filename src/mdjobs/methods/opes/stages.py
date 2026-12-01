"""The OPES stage list: the shared GROMACS preparation chain (or the start files of a finished run), then the unbiased
monitor run and OPES-explore production with the helix preset (opes_pipeline/make_plumed.py)."""

from __future__ import annotations

import os
import shlex
from pathlib import Path

from mdjobs.blocks.gromacs.stages import (
    HILLS_RECORD,
    GromacsRun,
    PlumedProtocol,
    equilibrated_source,
    plumed_stages,
    preparation_chain,
    start_files_stage,
)
from mdjobs.blocks.gromacs.topology import ndx_atoms, protein_atom_count, read_gro
from mdjobs.blocks.plumed import general
from mdjobs.blocks.plumed.presets import helix_alpharmsd
from mdjobs.core import log
from mdjobs.core.stages import Stage, StageContext
from mdjobs.core.state import atomic_write_text

from .config import parse_range

# (Gly hydrogen name, CV argument) combinations, in the legacy order (LEGACY_SPEC D6)
VARIANTS = ("HA1 helix.lessthan", "HA1 helix", "HA2 helix.lessthan", "HA2 helix")


def input_name(path) -> str:
    """Where build stores a system file of the job, relative to the job directory."""
    return f"inputs/{path.name}"


def gromacs_run(job) -> GromacsRun:
    system, engine, prod = job.system, job.engine, job.prod
    return GromacsRun(
        top=input_name(system.top),
        gro=input_name(system.gro),
        ndx=input_name(system.ndx),
        allowed_warnings=tuple(system.allowed_grompp_warnings),
        maxwarn=engine.maxwarn,
        gpu_flags=tuple(shlex.split(engine.gpu_flags)),
        plumed_threads=engine.plumed_num_threads,
        maxh=None if prod.maxh == "machine" else float(prod.maxh),
        production_ps=prod.ns * 1000.0,
        site_report=job.site_report,
    )


def helix_ranges(job) -> list[tuple[int, int]]:
    """Every residue range an ALPHARMSD of this job uses."""
    o = job.opes
    texts = [o.cv1.residues] + ([o.cv2.residues] if o.cv2 else []) + list(o.monitor_ranges)
    texts += [o.monitor_windows] if o.monitor_windows else []
    return [parse_range(t) for t in texts]


def helix_spec(job, gly: str, cvarg: str, restart: bool, mode: str) -> helix_alpharmsd.HelixSpec:
    """The make_plumed.py options the legacy driver passes: `probe` (all other options at their defaults), `monitor` (the
    unbiased run) or `production`."""
    o = job.opes
    ee_first, ee_last = parse_range(o.ee_residues)
    common = dict(
        gly=gly,
        cvarg=cvarg,
        restart=restart,
        ee_first=ee_first,
        ee_last=ee_last,
        r0=float(o.r0_nm),
        temperature=float(job.md.temp_k),
        barrier=float(o.barrier_kj),
    )
    if mode == "probe":
        # over every range a CV uses, so that a glycine anywhere in them is tested (172-198 for the legacy ALOX5 jobs)
        ranges = helix_ranges(job)
        first, last = min(r[0] for r in ranges), max(r[1] for r in ranges)
        return helix_alpharmsd.HelixSpec(first=first, last=last, flush=1, **common)
    first, last = parse_range(o.cv1.residues)
    first2, last2 = parse_range(o.cv2.residues) if o.cv2 else (0, 0)
    return helix_alpharmsd.HelixSpec(
        first=first,
        last=last,
        first2=first2,
        last2=last2,
        monitor_ranges=tuple(parse_range(t) for t in o.monitor_ranges),
        monitor_windows=parse_range(o.monitor_windows) if o.monitor_windows else None,
        pace=o.pace,
        sigma_min=float(o.sigma_min),
        colvar_stride=o.colvar_stride,
        state_stride=o.state_stride,
        monitor=mode == "monitor",
        **common,
    )


def uses_alpharmsd(job) -> bool:
    return job.plumed is None or any(cv.type == "alpharmsd" for cv in job.plumed.cvs)


def rmsd_references(job) -> dict[str, Path]:
    """{CV name: the reference file the job names}."""
    return {cv.name: cv.reference for cv in job.plumed.cvs if cv.type == "rmsd"} if job.plumed else {}


NO_ALPHARMSD = "HA1 none"  # plumed_variant.txt of a job without alpharmsd: no naming was tested


def candidates(job) -> tuple[str, ...]:
    return VARIANTS if uses_alpharmsd(job) else (NO_ALPHARMSD,)


def state_files(job) -> tuple[str, ...]:
    if job.plumed is None or job.plumed.bias.opes:
        return ("State.data",)
    return ("HILLS",) if job.plumed.bias.metad else ()


def general_writer(job):
    run = gromacs_run(job)

    def write(ctx: StageContext, directory: str, gly: str, cvarg: str, restart: bool, mode: str) -> None:
        gro = read_gro(ctx.path(run.gro))
        n_protein = job.system.protein_atoms
        if n_protein == "auto":
            n_protein = protein_atom_count(gro, job.system.protein_end_resname)
        target = ctx.path(directory)
        references = {
            name: os.path.relpath(ctx.path(input_name(path)), target) for name, path in rmsd_references(job).items()
        }
        result = general.build(
            general.System(gro.atoms, n_protein, ndx_atoms(ctx.path(run.ndx))),
            job.plumed,
            temperature=float(job.md.temp_k),
            mode=mode,
            gly=gly,
            cvarg=cvarg,
            restart=restart,
            references=references,
        )
        if mode != "probe":
            for line in result.resolved:
                log.info(f"CV atoms {line}")
        if result.molinfo_pdb is not None:
            atomic_write_text(target / general.MOLINFO_FILE, result.molinfo_pdb)
        atomic_write_text(target / "plumed.dat", result.plumed_dat)

    return write


def plumed_writer(job):
    run = gromacs_run(job)

    def write(ctx: StageContext, directory: str, gly: str, cvarg: str, restart: bool, mode: str) -> None:
        gro = read_gro(ctx.path(run.gro))
        n_protein = job.system.protein_atoms
        if n_protein == "auto":
            n_protein = protein_atom_count(gro, job.system.protein_end_resname)
        result = helix_alpharmsd.build(gro.atoms, n_protein, helix_spec(job, gly, cvarg, restart, mode))
        if mode != "probe":
            log.info(f"CV residues: {result.cv_residues}")
        target = ctx.path(directory)
        atomic_write_text(target / helix_alpharmsd.MOLINFO_FILE, result.molinfo_pdb)
        atomic_write_text(target / "plumed.dat", result.plumed_dat)

    return write


def build_stages(job) -> list[Stage]:
    run = gromacs_run(job)
    protocol = PlumedProtocol(
        writer=general_writer(job) if job.plumed else plumed_writer(job),
        # without an alpharmsd there is no naming variant to find: the probe only checks that PLUMED takes the input
        candidates=candidates(job),
        unbiased_files=("unbiased_colvar.dat", "unbiased_windows.dat"),
        production_files=("COLVAR", "Kernels.data", "State.data", "HILLS", HILLS_RECORD, "windows.dat"),
        state_files=state_files(job),
        structure_files=(helix_alpharmsd.MOLINFO_FILE,) if uses_alpharmsd(job) else (),
    )
    if job.start.mode == "from_state":
        prefix = job.start.prefix
        return [start_files_stage(prefix)] + plumed_stages(run, protocol, unbiased=False, source=lambda ctx: prefix)
    unbiased = job.stages.unbiased_ns > 0
    return preparation_chain(run) + plumed_stages(run, protocol, unbiased=unbiased, source=equilibrated_source)
