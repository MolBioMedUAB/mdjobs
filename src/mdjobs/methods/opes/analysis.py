"""`mdjobs analyse opes colvar|blocks|frames` (the legacy helpers; nice and detached on machines that ask for it)."""

from __future__ import annotations

import typer

from mdjobs.blocks.analysis import runtime
from mdjobs.core.errors import MdjobsError

app = typer.Typer(no_args_is_help=True, help="OPES analysis.")
PASS_THROUGH = {"allow_extra_args": True, "ignore_unknown_options": True}


def _run(ctx: typer.Context, main) -> None:
    args = runtime.prepare(list(ctx.args), ctx.command_path.split()[1:])
    if args is None:
        return
    try:
        main(args)
    except MdjobsError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(int(e.exit_code)) from e


@app.command("colvar", context_settings=PASS_THROUGH, add_help_option=False)
def colvar(ctx: typer.Context) -> None:
    """Convergence diagnostics of a COLVAR (COLVAR --barrier 100 [--cv helix.lessthan] [--cv2 ...])."""
    from mdjobs.blocks.analysis import opes_weights

    _run(ctx, lambda a: opes_weights.main(a, prog="mdjobs analyse opes colvar"))


@app.command("blocks", context_settings=PASS_THROUGH, add_help_option=False)
def blocks(ctx: typer.Context) -> None:
    """Block summary of a COLVAR ([COLVAR] [block_ns])."""
    from mdjobs.blocks.analysis import blocks as block_summary

    _run(ctx, lambda a: block_summary.main(a, prog="mdjobs analyse opes blocks"))


@app.command("frames", context_settings=PASS_THROUGH, add_help_option=False)
def frames(ctx: typer.Context) -> None:
    """PDB frames at CV values ([JOBDIR] --targets "3 7 10" --nper 2)."""
    from mdjobs.blocks.analysis import jobs

    _run(ctx, jobs.frames_main)
