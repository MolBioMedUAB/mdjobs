"""Analyses of a job directory that start an engine's tools: the cpptraj presets and extracting frames at CV values."""

from __future__ import annotations

import argparse

from ...core import identity as ident
from ...core.errors import ConfigError, MdjobsError
from ...core.jobdir import ResolvedJob, load_resolved
from ...engines import get_adapter
from . import cpptraj, frames, runtime


def _adapter(name: str, rj: ResolvedJob):
    """The engine as the machine running the analysis has it (else as the job's machine entry says)."""
    machine = runtime.current_machine()
    if machine is None or getattr(machine.engines, name, None) is None:
        machine = rj.machine
    return get_adapter(name, machine)


def cpptraj_main(argv: list[str] | None = None, prog: str = "mdjobs analyse cpptraj") -> None:
    ap = argparse.ArgumentParser(prog=prog, description="Run one of the cpptraj presets in an Amber job directory.")
    ap.add_argument("preset", choices=cpptraj.PRESETS)
    ap.add_argument("jobdir", nargs="?", default=".")
    ap.add_argument("--site", action="append", default=[], metavar="NAME=MASK,MASK", help="distance for site_check")
    ap.add_argument("--traj", action="append", default=[], help="trajectory pattern(s) instead of 07_Prod/08_Long")
    ap.add_argument("--reference", default="02_Min2.rst7")
    ap.add_argument("--print", action="store_true", dest="show", help="show the cpptraj input without running")
    ap.add_argument("--force", action="store_true", help="overwrite existing output files")
    a = ap.parse_args(argv)
    rj = load_resolved(a.jobdir)
    system = rj.job.system
    if not hasattr(system, "prmtop"):
        raise ConfigError(f"{rj.workdir}: the cpptraj presets need an Amber job (method {rj.plugin.name} is not)")
    stored = ident.read_identity(rj.workdir) or {}
    nsolute = stored.get("fields", {}).get("nsolute")
    if not isinstance(nsolute, int):
        raise ConfigError(f"{rj.workdir}: identity.json records no nsolute; rebuild the job directory")
    context = cpptraj.Context(
        protein_residues=system.protein_residues,
        nsolute=nsolute,
        reference=a.reference,
        trajectories=tuple(a.traj) or cpptraj.DEFAULT_TRAJ,
        sites=cpptraj.sites_from(a.site),
    )
    text, outputs = cpptraj.script(a.preset, rj.workdir, context)
    if a.show:
        print(text, end="")
        return
    existing = [o for o in outputs if (rj.workdir / o).exists()]
    if existing and not a.force:
        raise ConfigError(f"not overwriting {', '.join(existing)} in {rj.workdir}; move them away or use --force")
    folder = rj.workdir / "analysis"
    folder.mkdir(exist_ok=True)
    (folder / f"{a.preset}.cpptraj.in").write_text(text)
    adapter = _adapter("amber", rj)
    if adapter.cpptraj_command() is None:
        raise MdjobsError("cpptraj not found: set engines.cpptraj.path in machines.yaml")
    params = {"label": f"cpptraj {a.preset}", "input": f"analysis/{a.preset}.cpptraj.in", "parm": str(system.prmtop)}
    params["log"] = f"analysis/{a.preset}.log"
    result = runtime.run_program(adapter.call("cpptraj", params, None), rj.workdir, env=adapter.env())
    if not result.ok:
        raise MdjobsError(f"cpptraj failed (rc={result.rc}); see {rj.workdir}/{params['log']}")
    print(f"wrote {', '.join(outputs)} in {rj.workdir}")


def frames_main(argv: list[str] | None = None, prog: str = "mdjobs analyse opes frames") -> None:
    ap = argparse.ArgumentParser(
        prog=prog, description="Write PDB frames of the solute at chosen CV values (prod.xtc, COLVAR) into frames_cv/."
    )
    ap.add_argument("jobdir", nargs="?", default=".")
    ap.add_argument("--targets", default="3 7 10 13 15", help="CV values, space separated")
    ap.add_argument("--nper", type=int, default=2, help="frames per target")
    ap.add_argument("--tol", type=float, default=0.3)
    ap.add_argument("--min-sep-ps", type=float, default=3000)
    ap.add_argument("--stride-ps", type=float, default=None, help="xtc interval (default: the job's prod.save_ps)")
    a = ap.parse_args(argv)
    rj = load_resolved(a.jobdir)
    job = rj.job
    if not hasattr(job.system, "ndx"):
        raise ConfigError(f"{rj.workdir}: frames needs a GROMACS job (method {rj.plugin.name} is not)")
    run = rj.workdir
    for name in ("COLVAR", "prod.xtc", "prod.tpr"):
        if not (run / name).is_file():
            raise ConfigError(f"{run / name} does not exist")
    stride = a.stride_ps or job.prod.save_ps
    with open(run / "COLVAR") as fh:
        rows = frames.rows_of(fh)
    chosen = frames.select(rows, a.targets.split(), a.nper, a.tol, stride, a.min_sep_ps)
    out = run / "frames_cv"
    out.mkdir(exist_ok=True)
    listing = "".join(f"{f.line()}\n" for f in chosen)
    (out / "frames_list.txt").write_text(listing)
    print(listing, end="")
    adapter = _adapter("gromacs", rj)
    env = adapter.env() | {"OMP_NUM_THREADS": "1"}
    if not (out / "solute.tpr").is_file():
        params = {"label": "extract-tpr", "tpr": "prod.tpr", "ndx": f"inputs/{job.system.ndx.name}"}
        params |= {"out": "frames_cv/solute.tpr", "log": "frames_cv/convert.log"}
        result = runtime.run_program(adapter.call("extract-tpr", params, None), run, env=env, stdin_text="Solute\n")
        if not result.ok:
            raise MdjobsError(f"convert-tpr failed, see {out / 'convert.log'}")
    failed = 0
    for frame in chosen:
        target = f"frames_cv/{frame.filename()}"
        log_name = f"frames_cv/trjconv_{frame.tag}_{frame.time_ps}.log"
        params = {"label": "trjconv", "tpr": "frames_cv/solute.tpr", "trajectory": "prod.xtc", "out": target}
        params |= {"time_ps": frame.time_ps, "log": log_name}
        result = runtime.run_program(
            adapter.call("trjconv", params, None), run, env=env, stdin_text="Protein\nSystem\n"
        )
        if result.ok and (run / target).is_file():
            print(f"wrote {target}")
        else:
            failed += 1
            print(f"FAILED {target} (see {log_name})")
    if failed:
        raise MdjobsError(f"{failed} frame(s) failed")
