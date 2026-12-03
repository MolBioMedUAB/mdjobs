"""The `mdjobs` command line (CLAUDE.md §4): validate, build, submit, status, run, clone, machine, methods, dev new-method.

Only `mdjobs run` starts an engine (rule 4). submit and status call the SLURM client commands.
Method-specific `mdjobs analyse <method> ...` subcommands come from MethodPlugin.cli().
"""

from __future__ import annotations

import functools
import json
import os
from pathlib import Path
from typing import Optional

import typer

from .core import clone as cloning
from .core import jobdir, log, machines, registry
from .core import status as job_status
from .core.config import load_job
from .core.errors import ConfigError, ExitCode, MdjobsError

app = typer.Typer(
    add_completion=False, no_args_is_help=True, help="YAML-driven configuration, submission and monitoring of MD jobs."
)
dev_app = typer.Typer(no_args_is_help=True, help="Developer commands.")
analyse_app = typer.Typer(no_args_is_help=True, help="Analysis subcommands provided by the methods.")
app.add_typer(dev_app, name="dev")
app.add_typer(analyse_app, name="analyse")
convert_app = typer.Typer(
    no_args_is_help=True, help="Convert Amber systems to GROMACS (needs the convert extra: parmed, numpy, scipy)."
)
app.add_typer(convert_app, name="convert")

MachineOpt = typer.Option(
    None, "--machine", help="Machine name (default: $MDJOBS_MACHINE, else detected from machines.yaml)."
)
MachinesOpt = typer.Option(
    None,
    "--machines",
    help="machines.yaml to use (default: $MDJOBS_MACHINES, <repo>/machines.yaml, ~/.config/mdjobs/).",
)


def guarded(fn):
    """Turn MdjobsError into a one-line message and its exit code (2 for refused configuration, 1 for errors)."""

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except MdjobsError as e:
            typer.echo(f"error: {e}", err=True)
            raise typer.Exit(int(e.exit_code))

    return wrapper


@app.command()
@guarded
def validate(
    job_yaml: Path = typer.Argument(..., help="Job YAML"),
    machine: Optional[str] = MachineOpt,
    machines_file: Optional[Path] = typer.Option(None, "--machines", help="machines.yaml"),
) -> None:
    """Schema, machine capabilities and method checks. Never starts an engine."""
    loaded = load_job(job_yaml, machines_file=machines_file, machine_name=machine)
    issues = jobdir.core_issues(loaded)
    typer.echo(
        f"{loaded.yaml_path}: method {loaded.plugin.name} v{loaded.plugin.version}, machine {loaded.detected.name} "
        f"({loaded.detected.rule})"
    )
    for i in issues:
        typer.echo(str(i), err=i.severity == "error")
    n_err = sum(i.severity == "error" for i in issues)
    if n_err:
        typer.echo(f"validation FAILED: {n_err} error(s)", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_REFUSED))
    typer.echo("validation OK" + (f" ({len(issues)} warning(s))" if issues else ""))


@app.command()
@guarded
def build(
    job_yaml: Path = typer.Argument(..., help="Job YAML"),
    clear_stale: bool = typer.Option(
        False,
        "--clear-stale",
        help="state.json still says queued/running but you checked squeue and the job is gone.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Build into a non-empty directory of a different identity; hand-edited inputs are replaced (copies in .replaced/).",
    ),
    machine: Optional[str] = MachineOpt,
    machines_file: Optional[Path] = typer.Option(None, "--machines", help="machines.yaml"),
) -> None:
    """Create or refresh the job directory (inputs/, job.resolved.yaml, identity.json). Never starts an engine."""
    loaded = load_job(job_yaml, machines_file=machines_file, machine_name=machine)
    issues = jobdir.core_issues(loaded)
    for i in issues:
        typer.echo(str(i), err=i.severity == "error")
    if jobdir.has_errors(issues):
        typer.echo("not building: fix the errors above (run `mdjobs validate` for the full list)", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_REFUSED))
    rep = jobdir.build_job(loaded, force=force, clear_stale=clear_stale)
    typer.echo(
        f"built {rep.workdir}: {len(rep.written)} file(s) written"
        + (f", {len(rep.kept)} hand-edited kept" if rep.kept else "")
        + (f", {len(rep.replaced)} hand-edited replaced" if rep.replaced else "")
    )
    for w in rep.warnings:
        log.warn(w)


@app.command()
@guarded
def submit(
    target: Path = typer.Argument(..., help="Job YAML (built first) or a built job directory"),
    chain: int = typer.Option(1, "--chain", help="Submit N jobs, each starting when the previous one ended."),
    smoke: bool = typer.Option(False, "--smoke", help="Submit a smoke run (tiny version of every stage in dryrun/)."),
    print_only: bool = typer.Option(False, "--print", help="Show the sbatch command(s) without submitting."),
    rep: Optional[int] = typer.Option(
        None,
        "--rep",
        "-r",
        min=0,
        help="Submit this replica of the job YAML: writes JOB_repN.yaml next to it (never overwrites) and submits that.",
    ),
    machine: Optional[str] = MachineOpt,
    machines_file: Optional[Path] = typer.Option(None, "--machines", help="machines.yaml"),
) -> None:
    """Build if needed, then sbatch. Jobs are submitted from the machine that runs them."""
    from .core.slurm import submit as slurm_submit

    if target.is_dir():
        if rep is not None:
            raise ConfigError(
                f"{target} is a built job directory and its replica is fixed: use `mdjobs submit JOB.yaml --rep {rep}` "
                "with the job file"
            )
        built = jobdir.load_resolved(target)
        here = machines.detect_machine(machines_file, machine).name
        if here != built.machine_name and not print_only:
            raise ConfigError(f"{target} was built for machine '{built.machine_name}', but this is '{here}'")
        workdir = built.workdir
    else:
        copy = None if rep is None else cloning.replica_file(target, rep)
        if copy is not None:
            target = copy.path
        loaded = load_job(
            target, machines_file=machines_file, machine_name=machine, text=None if copy is None else copy.text
        )
        if loaded.job.machine and loaded.job.machine != loaded.detected.name and not print_only:
            raise ConfigError(
                f"{target} names machine '{loaded.job.machine}', but this is '{loaded.detected.name}': submit it there"
            )
        issues = jobdir.core_issues(loaded)
        for i in issues:
            typer.echo(str(i), err=i.severity == "error")
        if jobdir.has_errors(issues):
            typer.echo("not submitting: fix the errors above", err=True)
            raise typer.Exit(int(ExitCode.CONFIG_REFUSED))
        if copy is not None:
            if copy.new:  # only now: a refused job leaves no file behind
                copy.write()
            log.info(f"replica {rep}: {'wrote' if copy.new else 'using'} {copy.path}")
        for w in jobdir.build_job(loaded).warnings:
            log.warn(w)
        workdir = loaded.job.workdir
    out = slurm_submit.submit(workdir, chain=chain, smoke=smoke, print_only=print_only)
    if print_only:
        typer.echo("\n".join(out))
    else:
        typer.echo(f"submitted {len(out)} job(s) for {workdir}: {' '.join(out)}")


@app.command()
@guarded
def status(
    targets: Optional[list[Path]] = typer.Argument(None, help="Job directories, folders or job YAMLs (default: .)"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
    machine: Optional[str] = MachineOpt,
    machines_file: Optional[Path] = typer.Option(None, "--machines", help="machines.yaml"),
) -> None:
    """Stage, progress, last exit and SLURM state of jobs. Reads files and asks squeue/sacct; never starts an engine."""
    dirs = job_status.target_dirs(targets or [], machines_file=machines_file, machine=machine)
    if not dirs:
        typer.echo("no job directory found here (give a job directory or a job YAML)")
        return
    rows = [job_status.describe(d) for d in dirs]
    job_status.add_queue(rows)
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
    else:
        typer.echo(job_status.table(rows))


@app.command()
@guarded
def clone(
    job_yaml: Path = typer.Argument(..., help="Job YAML"),
    replica: str = typer.Option(..., "--replica", help="Replica number(s): 2, 2-4 or 2,5"),
) -> None:
    """Write one job YAML per replica (JOB_rep2.yaml, ...); {replica} in workdir keeps their directories apart."""
    for path in cloning.clone(job_yaml, cloning.parse_replicas(replica)):
        typer.echo(f"wrote {path}")


@app.command()
@guarded
def run(
    workdir: Path = typer.Argument(..., help="Built job directory"),
    smoke: bool = typer.Option(
        False, "--smoke", help="Tiny version of every stage in <workdir>/dryrun (legacy DRY_RUN)."
    ),
    allow_config_change: bool = typer.Option(
        False, "--allow-config-change", help="Continue although the identity changed."
    ),
) -> None:
    """JOB-SIDE entry point (called by submit.sbatch): runs the stages. The only command that starts an engine."""
    from .core.slurm.staging import execute

    code = execute(workdir, smoke=smoke, allow_config_change=allow_config_change)
    if code == ExitCode.WALLTIME and os.environ.get("MDJOBS_WRAPPER"):
        log.info("wall-time budget reached (exit code 4, resubmit to continue): reported to SLURM as success")
        code = 0
    raise typer.Exit(code)


@app.command()
@guarded
def machine(
    check: bool = typer.Option(False, "--check", help="Also verify that configured paths exist (no engine is called)."),
    name: Optional[str] = typer.Option(None, "--machine", help="Machine name"),
    machines_file: Optional[Path] = typer.Option(None, "--machines", help="machines.yaml"),
) -> None:
    """Show the detected machine, the rule that matched, paths, engines and capabilities."""
    det = machines.detect_machine(machines_file, name)
    m = det.machine
    typer.echo(f"machine: {det.name}\nrule:    {det.rule}\nfile:    {det.file}")
    typer.echo(f"paths:   home={machines.expand(m.paths.home)} data={m.paths.data} scratch={m.paths.scratch}")
    typer.echo(f"engines: {', '.join(sorted(m.model_dump(exclude_none=True)['engines'])) or '(none)'}")
    typer.echo(f"capabilities: {', '.join(sorted(m.capabilities())) or '(none)'}")
    if check:
        bad = 0
        for status, key, detail in machines.check_machine(det.name, m):
            typer.echo(f"  [{status:10s}] {key}: {detail}")
            bad += status == "MISSING"
        if bad:
            typer.echo(
                f"machine --check: {bad} configured path(s) missing on this host (machine '{det.name}')", err=True
            )
            raise typer.Exit(1)
        typer.echo("machine --check: OK (existence of paths only; no engine was called)")


@app.command()
@guarded
def methods(all_: bool = typer.Option(False, "--all", help="Include private methods such as the template.")) -> None:
    """List registered methods, their engines, versions and example YAMLs."""
    for p in registry.all_plugins(include_private=all_):
        mod = __import__(type(p).__module__.rsplit(".", 1)[0], fromlist=["x"])
        ex = sorted((Path(mod.__file__).parent / "examples").glob("*.yaml"))
        typer.echo(
            f"{p.name:16s} v{p.version:6s} engines={','.join(sorted(p.engines)):16s} examples={', '.join(e.name for e in ex) or '-'}"
        )


@dev_app.command("new-method")
@guarded
def new_method(
    name: str = typer.Argument(..., help="Method name (lowercase, digits, _)"),
    engine: str = typer.Option(..., "--engine", help="mock | amber | gromacs | gromacs_plumed"),
    kind: str = typer.Option("all", "--kind", help="engine | segmented | checkpointed | generate-check | probe | all"),
    root: Optional[Path] = typer.Option(None, "--root", help="Repository root (default: this checkout)"),
) -> None:
    """Scaffold methods/NAME from methods/_template (+ tests stub and METHOD.md)."""
    from .scaffold import scaffold

    files = scaffold(name, engine, kind, root)
    typer.echo(f"scaffolded method '{name}' ({kind}, engine {engine}): {len(files)} file(s)")
    for f in files:
        typer.echo(f"  {f}")
    if engine != "mock":
        typer.echo(
            f"note: the scaffolded stages still call the mock engine's operations; replace them with blocks for '{engine}' "
            "before running the conformance tests"
        )
    typer.echo(
        "next: write the method card (METHOD.md) and get it approved before any code (docs/ADDING_A_METHOD.md §1)"
    )


@analyse_app.command(
    "cpptraj", context_settings={"allow_extra_args": True, "ignore_unknown_options": True}, add_help_option=False
)
@guarded
def analyse_cpptraj(ctx: typer.Context) -> None:
    """cpptraj presets: image, prot_rmsd, site_check, solution_check, strip_solvent (PRESET [JOBDIR])."""
    from .blocks.analysis import jobs, runtime

    args = runtime.prepare(list(ctx.args), ctx.command_path.split()[1:])
    if args is not None:
        jobs.cpptraj_main(args)


_PASS_THROUGH = {"allow_extra_args": True, "ignore_unknown_options": True}


@convert_app.command("amber2gmx", context_settings=_PASS_THROUGH, add_help_option=False)
def convert_amber2gmx(ctx: typer.Context) -> None:
    """Amber prmtop + rst7 -> GROMACS top, gro, ndx (--prmtop --rst7 --prefix)."""
    from .convert import amber2gmx

    amber2gmx.main(list(ctx.args), prog="mdjobs convert amber2gmx")


@convert_app.command("check-topology", context_settings=_PASS_THROUGH, add_help_option=False)
def convert_check_topology(ctx: typer.Context) -> None:
    """Compare a converted topology with sander energies (TOP GRO SANDER_TERMS.json [RST7])."""
    from .convert import check_topology

    check_topology.main(list(ctx.args), prog="mdjobs convert check-topology")


@dev_app.command("yaml-reference")
def yaml_reference(
    output: Path = typer.Option(None, "--output", help="File to write (default: <repo>/docs/yaml_reference.md)"),
) -> None:
    """Regenerate the YAML key reference from the job models and method cards."""
    from .yaml_reference import render

    target = output or machines.REPO_ROOT / "docs" / "yaml_reference.md"
    target.write_text(render())
    typer.echo(f"wrote {target}")


def _add_method_analyses() -> None:
    """`mdjobs analyse <method> ...` from every method that provides subcommands (MethodPlugin.cli)."""
    for plugin in registry.all_plugins():
        try:
            sub = plugin.cli()
        except Exception as e:  # a broken analysis must not break the other commands
            log.warn(f"method {plugin.name}: no analyse subcommands ({type(e).__name__}: {e})")
            continue
        if sub is not None:
            analyse_app.add_typer(sub, name=plugin.name)


_add_method_analyses()

if __name__ == "__main__":  # pragma: no cover
    app()
