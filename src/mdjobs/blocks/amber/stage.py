"""One pmemd run as an EngineStage: the `run()` and `finish()` functions of gamd_pipeline/run_MD.sh.

mdin = rendered input with the seed (and, for production, nstlim) filled in; engine output to NAME.log (overwritten per attempt);
box-change restarts; checks; saved coordinates; NAME.done. Smoke runs apply the legacy DRY_RUN reductions to the mdin."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ...core import log
from ...core.errors import MdjobsError
from ...core.plugin import Decision, EngineStage, Marker, StageContext
from ...core.proc import EngineCall, ProcResult
from . import sanity
from .config import GamdConfig, GateConfig, MDConfig, SanityConfig
from .namelist import has_restraint, is_md, is_npt, sed_first

SMOKE_SED = [
    (r"maxcyc=[0-9]+", "maxcyc=20"),
    (r"ncyc=[0-9]+", "ncyc=10"),
    (r"nstlim=[0-9]+", "nstlim=20"),
    (r"ntpr=[0-9]+", "ntpr=10"),
    (r"ntwr=[0-9]+", "ntwr=20"),
    (r"ntwx=[0-9]+", "ntwx=10"),
]


@dataclass(frozen=True)
class AmberChain:
    """What the Amber blocks need from a job. `prmtop` and `inpcrd` are absolute."""

    system_type: str
    prmtop: Path
    inpcrd: Path
    replica: int
    md: MDConfig
    sanity: SanityConfig
    gate: GateConfig
    gamd: GamdConfig | None = None


def seed(replica: int, offset: int, ordinal: int) -> int:
    """ig = replica*100000 + offset + stage ordinal (offset 0, GaMD 9000)."""
    return replica * 100000 + offset + ordinal


def _tail(path: Path, n: int) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-n:])
    except OSError:
        return ""


def _read(path: Path) -> str:
    return path.read_text(errors="replace") if path.is_file() else ""


def _nonempty(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


@dataclass
class PmemdRun:
    chain: AmberChain
    name: str
    template: str  # rendered input, relative to the run directory
    ordinal: Callable[[StageContext], int]
    start: Callable[[StageContext], str]
    device: str = "gpu"
    nstlim: Callable[[StageContext], int | None] = lambda ctx: None
    box_retry: bool = False  # setup stages only; used when the input is NPT
    density_check: bool = False
    seed_offset: int = 0
    smoke_sed: list = field(default_factory=lambda: list(SMOKE_SED))
    before: Callable[[StageContext], None] | None = None
    after: Callable[[StageContext], str | None] | None = None  # runs after the checks; returns an error message or None
    prmtop: Path | None = None  # another topology than the job's (08_Long: HMR)

    # ------------------------------------------------------------------ call
    def _device(self) -> str:
        if any(self.name.startswith(prefix) for prefix in self.chain.md.cpu_stages):
            return "cpu"
        return self.device

    def make_call(self, ctx: StageContext, start: str) -> EngineCall:
        name = self.name
        mdin = ctx.path(f"{name}.mdin").read_text()
        ctx.path(f"{name}.log").unlink(missing_ok=True)  # the legacy driver overwrites it on every attempt
        params = {
            "label": name,
            "device": self._device(),
            "i": f"{name}.mdin",
            "o": f"{name}.out",
            "p": str(ctx.local(self.prmtop or self.chain.prmtop)),
            "c": start,
            "r": f"{name}.rst7",
            "ref": start
            if has_restraint(mdin)
            else None,  # the stage's own start coordinates, also after a box restart
            "x": f"{name}.nc" if is_md(mdin) else None,
            "inf": f"{name}.mdinfo",
        }
        call = ctx.engine.call("pmemd", params, ctx)
        log.run(f"{name}  engine: {' '.join(call.argv[: call.argv.index('-O')])}  start: {start}")
        return call

    def build_call(self, ctx: StageContext) -> EngineCall:
        if self.before:
            self.before(ctx)
        start = self.start(ctx)
        if not _nonempty(ctx.path(start)):
            raise MdjobsError(f"{self.name}: start coordinates {start} not found (check the earlier stages)")
        text = ctx.path(self.template).read_text()
        if ctx.smoke:
            text = sed_first(text, self.smoke_sed)
        replacements = [("ig=-1", f"ig={seed(self.chain.replica, self.seed_offset, self.ordinal(ctx))}")]
        steps = self.nstlim(ctx)
        if steps:
            replacements.append((r"nstlim=[0-9]+", f"nstlim={steps}"))
        ctx.path(f"{self.name}.mdin").write_text(sed_first(text, replacements))
        return self.make_call(ctx, start)

    # ------------------------------------------------------------------ result
    def on_result(self, ctx: StageContext, res: ProcResult, attempt: int) -> Decision:
        name, md = self.name, self.chain.md
        out_path, rst, mdin_path = ctx.path(f"{name}.out"), ctx.path(f"{name}.rst7"), ctx.path(f"{name}.mdin")
        out = _read(out_path)
        if sanity.BOX_MESSAGE in res.new_output() or sanity.BOX_MESSAGE in out:
            return self._box_restart(ctx, attempt, rst, mdin_path)
        if not res.ok:
            return Decision.fail(
                f"{name}: engine exited with status {res.rc}; last lines of {name}.log:\n{_tail(ctx.path(f'{name}.log'), 15)}\n"
                f"--- last lines of {name}.out:\n{_tail(out_path, 30)}"
            )
        if not _nonempty(rst):
            return Decision.fail(f"{name}: no restart written")
        for written in (rst, out_path):  # left over from an earlier, killed attempt?
            if written.is_file() and written.stat().st_mtime_ns < mdin_path.stat().st_mtime_ns:
                return Decision.fail(
                    f"{name}: {written.name} is older than {name}.mdin: this run did not write it (leftover of an earlier attempt)"
                )
        if sanity.numerical_problem(out):
            return Decision.fail(f"{name}: numerical problem in {name}.out")
        mdin = mdin_path.read_text()
        limits = self.chain.sanity
        if limits.enabled and is_md(mdin):
            problem, info = sanity.check(name, out, self.density_check, limits.density_min, limits.density_max)
            if info:
                log.info(info)
            if problem:
                rst.replace(ctx.path(f"{name}.rst7.FAILED"))
                return Decision.fail(problem)
        if self.after:
            problem = self.after(ctx)
            if problem:
                return Decision.fail(problem)
        if md.save_coords:
            save_coords(ctx, self.chain, name, self.prmtop)
        return Decision.done()

    def _box_restart(self, ctx: StageContext, attempt: int, rst: Path, mdin: Path) -> Decision:
        name, limit = self.name, self.chain.md.max_box_restarts
        allowed = self.box_retry and is_npt(ctx.path(self.template).read_text())
        base = name.rsplit("_", 1)[0] if name[-4:-3] == "_" and name[-3:].isdigit() else name
        if not allowed or attempt >= limit:
            return Decision.fail(
                f"{name}: pmemd stopped with '{sanity.BOX_MESSAGE}' (restarts used: {attempt}). See {name}.log; options: raise "
                f'md.max_box_restarts or run the stage on the CPU (md.cpu_stages: ["{base}"]).'
            )
        if not (_nonempty(rst) and rst.stat().st_mtime_ns > mdin.stat().st_mtime_ns):
            return Decision.fail(
                f"{name}: box-change stop before the first restart was written; run this stage on the CPU: "
                f'md.cpu_stages: ["{base}"]'
            )
        new_start = f"{name}.boxrestart{attempt + 1}.rst7"
        rst.replace(ctx.path(new_start))
        log.box(
            f"{name}: box changed too much for the GPU grid; restart {attempt + 1} of {limit} from {new_start} "
            "(the stage is re-run in full)"
        )
        return Decision.retry(self.make_call(ctx, new_start))

    def watch(self, ctx: StageContext, proc) -> bool:
        """Stop an MD stage as soon as fields overflow (box/energy blow-up), instead of after hours."""
        mdin = ctx.path(f"{self.name}.mdin")
        if not mdin.is_file() or not is_md(mdin.read_text()):
            return False
        out = ctx.path(f"{self.name}.out")
        if _nonempty(out) and sanity.overflow_lines(out.read_text(errors="replace")):
            log.watch(f"{self.name}: overflowed fields (****) in {self.name}.out: stopping the engine")
            return True
        return False

    def stage(self) -> EngineStage:
        name = self.name
        return EngineStage(
            name=name,
            build_call=self.build_call,
            marker=Marker(f"{name}.done"),
            inputs=[self.template],
            outputs=[f"{name}.mdin", f"{name}.out", f"{name}.rst7"],
            on_result=self.on_result,
            watch=(self.chain.sanity.watch_s, self.watch) if self.chain.sanity.enabled else None,
            max_attempts=self.chain.md.max_box_restarts + 2,
        )


def save_coords(ctx: StageContext, chain: AmberChain, name: str, prmtop: Path | None = None) -> None:
    """coords/NAME.rst7 (copy) and coords/NAME.pdb (cpptraj; a failure only warns)."""
    coords = ctx.path("coords")
    coords.mkdir(exist_ok=True)
    shutil.copyfile(ctx.path(f"{name}.rst7"), coords / f"{name}.rst7")
    if ctx.engine.cpptraj_command() is None:
        log.warn(f"cpptraj not found: coords/{name}.pdb not written")
        return
    lines = [f"parm {ctx.local(prmtop or chain.prmtop)}", f"trajin {name}.rst7"]
    lines.append(f"strip !({chain.md.pdb_mask})" if chain.md.pdb_mask else "")
    lines += [f"trajout coords/{name}.pdb pdb", "run", "quit"]
    script, out = f"coords/{name}.cpptraj.in", f"coords/{name}.cpptraj.log"
    ctx.path(script).write_text("\n".join(lines) + "\n")
    ctx.path(out).unlink(missing_ok=True)
    res = ctx.run(ctx.engine.call("cpptraj", {"label": f"{name}.cpptraj", "input": script, "log": out}, ctx))
    if res.ok:
        ctx.path(script).unlink(missing_ok=True)
        ctx.path(out).unlink(missing_ok=True)
    else:
        log.warn(f"coords/{name}.pdb failed, see {out}")
