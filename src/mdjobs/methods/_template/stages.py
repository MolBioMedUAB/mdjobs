"""Stage list of the `_template` method: one stage of every runnable type, on the mock engine.

Order: min, equil (EngineStage) -> generate -> probe -> prod (SegmentedStage) -> gate (CheckStage) -> long (CheckpointedStage).
Marker comments (`# kind-begin: X` / `# kind-end: X`) are consumed by `mdjobs dev new-method --kind`.
"""

from __future__ import annotations

import math

from mdjobs.core.plugin import (
    CheckpointedStage,
    CheckStage,
    EngineStage,
    Extend,
    GenerateStage,
    Marker,
    Pass,
    ProbeStage,
    SegmentedStage,
    Stage,
    StageContext,
    Stop,
)


def seed(job, ordinal: int) -> int:
    """replica*100000 + ordinal (the Amber seed formula; a pure function of the job and the stage position)."""
    return job.replica * 100000 + ordinal


def _engine_stage(job, name: str, template: str, steps: int, ordinal: int, restart_in: str | None) -> EngineStage:
    def build_call(ctx: StageContext):
        params = {
            "label": name,
            "in": f"inputs/{template}.in",
            "restart_in": restart_in,
            "out": f"{name}.out",
            "steps": steps,
            "seed": seed(job, ordinal),
        }
        return ctx.engine.call("run", params, ctx)

    ins = [f"inputs/{template}.in"] + ([restart_in] if restart_in else [])
    return EngineStage(
        name=name, build_call=build_call, marker=Marker(f"{name}.done"), inputs=ins, outputs=[f"{name}.out"]
    )


# kind-begin: segmented
def prod_stage(job, total: float | None = None) -> SegmentedStage:
    """prod_001, prod_002, ... of seg_units each. `total` overrides the length (used by the gate extension)."""
    t = job.toy

    def segment(ctx: StageContext, k: int, size: float) -> EngineStage:
        prev = "equil.out" if k == 1 else f"prod_{k - 1:03d}.out"
        return _engine_stage(job, f"prod_{k:03d}", "prod", round(size * t.steps_per_unit), 10 + k, prev)

    if total is not None:
        length = lambda ctx: total  # noqa: E731
    else:
        length = lambda ctx: t.seg_units if ctx.smoke else t.prod_units  # noqa: E731  (smoke: one short segment)
    return SegmentedStage(name="prod", total=length, segment_size=t.seg_units, segment=segment)


# kind-end: segmented


# kind-begin: check
def _finished_units(job, ctx: StageContext) -> float:
    return len(list(ctx.workdir.glob("prod_[0-9][0-9][0-9].done"))) * job.toy.seg_units


def gate_stage(job) -> CheckStage:
    t = job.toy

    def check(ctx: StageContext):
        if ctx.smoke or not t.gate_enabled:
            return Pass("skipped (disabled or smoke run)")
        have = _finished_units(job, ctx)
        if have >= t.gate_min_units:
            return Pass(f"{have:g} units of production")
        need = t.gate_min_units - have
        if need <= t.gate_extend_units:
            target = have + math.ceil(need / t.seg_units) * t.seg_units
            return Extend(
                f"only {have:g} of {t.gate_min_units:g} units; extending to {target:g}", [prod_stage(job, target)]
            )
        return Stop(
            f"only {have:g} of {t.gate_min_units:g} units and gate_extend_units={t.gate_extend_units:g} is not enough: "
            "raise toy.prod_units or toy.gate_extend_units"
        )

    def fingerprint(ctx: StageContext) -> str:
        return f"{t.gate_enabled}|{t.gate_min_units}|{t.gate_extend_units}|{_finished_units(job, ctx)}|{ctx.smoke}"

    return CheckStage(name="gate", check=check, fingerprint=fingerprint)


# kind-end: check


# kind-begin: generate
def generate_stage(job) -> GenerateStage:
    def generate(ctx: StageContext) -> None:
        # a real method derives inputs from earlier outputs here (e.g. GaMD inputs from 07 + NATOM, plumed.dat)
        src = ctx.path("equil.out").read_text()
        ctx.path("generated.in").write_text(f"# generated from equil.out\n{src}")

    return GenerateStage(name="generate", generate=generate, inputs=["equil.out"], outputs=["generated.in"])


# kind-end: generate


# kind-begin: probe
def probe_stage(job) -> ProbeStage:
    def try_candidate(ctx: StageContext, cand: str) -> bool:
        out = f"probe_{cand}.out"
        res = ctx.run(ctx.engine.call("probe", {"label": f"probe_{cand}", "variant": cand, "out": out}, ctx))
        return res.ok and ctx.path(out).exists() and ctx.path(out).stat().st_size > 0  # like a non-empty COLVAR

    return ProbeStage(
        name="probe", candidates=list(job.toy.probe_candidates), try_candidate=try_candidate, result_file="variant.txt"
    )


# kind-end: probe


# kind-begin: checkpointed
def long_stage(job) -> CheckpointedStage:
    t = job.toy

    def build_call(ctx: StageContext, resuming: bool):
        units = min(t.long_units, 1) if ctx.smoke else t.long_units
        params = {
            "label": "long",
            "in": "inputs/long.in",
            "out": "long.out",
            "ckpt": "long.ckpt",
            "total": round(units * t.steps_per_unit),
            "seed": seed(job, 99),
            "maxh": ctx.maxh_left(),
            "resume": resuming,
        }
        return ctx.engine.call("ckrun", params, ctx)

    return CheckpointedStage(
        name="long",
        build_call=build_call,
        marker=Marker("long.done"),
        resume_files=["long.ckpt"],
        inputs=["inputs/long.in"],
        outputs=["long.out"],
    )


# kind-end: checkpointed


def build_stages(job) -> list[Stage]:
    stages: list[Stage] = [
        _engine_stage(job, "min", "min", job.toy.equil_steps, 1, None),
        _engine_stage(job, "equil", "equil", job.toy.equil_steps, 2, "min.out"),
    ]
    # kind-begin: generate
    stages.append(generate_stage(job))
    # kind-end: generate
    # kind-begin: probe
    stages.append(probe_stage(job))
    # kind-end: probe
    # kind-begin: segmented
    stages.append(prod_stage(job))
    # kind-end: segmented
    # kind-begin: check
    stages.append(gate_stage(job))
    # kind-end: check
    # kind-begin: checkpointed
    stages.append(long_stage(job))
    # kind-end: checkpointed
    return stages
