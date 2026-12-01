"""`mdjobs analyse gamd reweight-prep|reweight-pmf`: the legacy reweighting arguments, passed through unchanged."""

from __future__ import annotations

import typer

from mdjobs.blocks.analysis import runtime

app = typer.Typer(no_args_is_help=True, help="GaMD reweighting.")
PASS_THROUGH = {"allow_extra_args": True, "ignore_unknown_options": True}


def _reweight(ctx: typer.Context, command: str) -> None:
    args = runtime.prepare(list(ctx.args), ctx.command_path.split()[1:])
    if args is None:
        return
    from mdjobs.blocks.analysis import reweight  # numpy: only when used

    reweight.main([command, *args], prog="mdjobs analyse gamd reweight")


@app.command("reweight-prep", context_settings=PASS_THROUGH, add_help_option=False)
def prep(ctx: typer.Context) -> None:
    """gamd.log files -> weights.dat (--logs ... --temp 310 --out weights.dat)."""
    _reweight(ctx, "prep")


@app.command("reweight-pmf", context_settings=PASS_THROUGH, add_help_option=False)
def pmf(ctx: typer.Context) -> None:
    """weights.dat + CV series -> free-energy profile or surface (--weights --cv --temp ...)."""
    _reweight(ctx, "pmf")
