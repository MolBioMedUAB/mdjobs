"""The generic conformance checks (CLAUDE.md §3.4) as plain functions of (Harness). tests/conformance/test_*.py parametrize them over
the registry; tests/core/test_scaffold.py calls them for freshly scaffolded methods."""

from __future__ import annotations

import json
import re
import subprocess
import typing

import pytest
import yaml
from helpers import SimulatedKill, get_dotted, matches, method_dir, snapshot
from pydantic import BaseModel

from mdjobs.core import identity, jobdir
from mdjobs.core.errors import ConfigError
from mdjobs.core.plugin import SegmentedStage
from mdjobs.core.runner import Hooks

PROVENANCE = ("literature", "user decision", "legacy script", "agent proposal — unconfirmed")


def _all_key_paths(d, prefix=()):
    if isinstance(d, dict):
        for k, v in d.items():
            yield prefix + (k,)
            yield from _all_key_paths(v, prefix + (k,))


def check_examples_validate(h):
    examples = sorted(h.src_examples.glob("*.yaml"))
    assert examples, f"{h.plugin.name}: no examples/*.yaml"
    for ex in examples:
        h.example = ex.name
        p = h.write_job()
        loaded = h.load(p)
        issues = jobdir.core_issues(loaded)
        assert not jobdir.has_errors(issues), [str(i) for i in issues]
        unreduced = p.parent / "unreduced.yaml"  # the example exactly as written must validate too
        unreduced.write_text(ex.read_text())
        issues = jobdir.core_issues(h.load(unreduced))
        assert not jobdir.has_errors(issues), [str(i) for i in issues]
        # a typo in ANY key fails
        raw = yaml.safe_load(ex.read_text())
        for path in _all_key_paths(raw):
            r = json.loads(json.dumps(raw))
            node = r
            for k in path[:-1]:
                node = node[k]
            node[path[-1] + "x"] = node.pop(path[-1])
            q = p.parent / "typo.yaml"
            q.write_text(yaml.safe_dump(r, sort_keys=False))
            with pytest.raises(ConfigError):
                h.load(q)


def check_build_deterministic(h):
    p = h.write_job()
    wd = h.build(p)
    first = snapshot(wd, include_volatile=True)
    h.build(p)  # in place: no change
    assert snapshot(wd, include_volatile=True) == first
    import shutil

    shutil.rmtree(wd)
    h.build(p)  # from scratch: identical bytes
    assert snapshot(wd, include_volatile=True) == first
    assert not any(".build-" in k for k in first)


def check_full_run(h):
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    rj = jobdir.load_resolved(wd)
    ctx = jobdir.make_context(rj)
    for st in rj.plugin.stages(rj.job):
        assert st.is_done(ctx), f"stage {st.name} not done"
        for out in st.declared_outputs(ctx):
            assert (wd / out).exists(), f"stage {st.name}: declared output {out} missing"
    spec = rj.plugin.outputs(rj.job)
    files = [p.relative_to(wd).as_posix() for p in wd.rglob("*") if p.is_file()]
    assert any(matches(f, spec.results) for f in files), "no file matches outputs().results"
    st = json.loads((wd / "state.json").read_text())
    assert st["status"] == "finished" and st["last_exit"] == 0


def _baseline(h):
    wd = h.build(h.write_job(tag="base"))
    h.clear_mock_log()
    assert h.run(wd, hooks=Hooks(after_stage=lambda i, s: None)) == 0
    return wd, h.snapshot(wd), h.mock_calls()


def check_kill_resume(h):
    base_wd, base, labels = _baseline(h)
    n_hooks = []
    wd = h.build(h.write_job(tag="count"))
    assert h.run(wd, hooks=Hooks(after_stage=lambda i, s: n_hooks.append(i))) == 0
    # (a) kill between stages, in-process
    for k in range(len(n_hooks)):
        wd = h.build(h.write_job(tag=f"kill{k}"))

        def hook(i, s, k=k):
            if i == k:
                raise SimulatedKill()

        with pytest.raises(SimulatedKill):
            h.run(wd, hooks=Hooks(after_stage=hook))
        assert h.run(wd) == 0, f"resume after stage index {k} failed"
        assert h.snapshot(wd) == base, f"resume after stage index {k} gave different files"
    # (b) real SIGKILL of the runner right after each engine call (mock engine kills its parent)
    for lab in labels:
        wd = h.build(h.write_job(tag=f"sig_{lab}"))
        cp = h.run_subprocess(wd, env={"MOCK_KILL_PARENT": lab})
        assert cp.returncode == -9, (lab, cp.returncode, cp.stdout, cp.stderr)
        assert h.run_subprocess(wd).returncode == 0, f"resume after SIGKILL at {lab}"
        assert h.snapshot(wd) == base, f"resume after SIGKILL at {lab} gave different files"


def check_identity(h):
    wd = h.build(h.write_job(tag="idn"))
    ident = identity.read_identity(wd)
    assert ident["fields"], "identity() returned no fields"
    targets = [("fields", i) for i in range(len(ident["fields"]))] + [
        ("sha256", i) for i in range(len(ident["sha256"]))
    ]
    for sect, idx in targets:
        d = h.build(h.write_job(tag=f"idn_{sect}_{idx}"))
        stored = identity.read_identity(d)
        key = sorted(stored[sect])[idx]
        stored[sect][key] = "mutated-" + str(stored[sect][key])
        identity.write_identity(d, stored)
        assert h.run(d) == 2, f"changing identity {sect}.{key} must exit 2"
        assert not (d / "state.json").exists() or json.loads((d / "state.json").read_text())["status"] != "running"
        assert h.run(d, allow=True) == 0, f"--allow-config-change must let {sect}.{key} through"
    # build refuses a changed identity (hint in conformance.yaml)
    hint = h.hints.get("identity_mutation")
    assert hint, (
        f"{h.plugin.name}: conformance.yaml must give identity_mutation (a job key whose change refuses a build)"
    )
    p = h.write_job(tag="idb")
    h.build(p)
    q = h.write_job({hint["path"]: hint["value"]}, tag="idb")  # same workdir, other identity
    with pytest.raises(ConfigError):
        h.build(q)
    h.build(q, force=True)
    # lengths extend (mandatory for a method with a segmented stage)
    hint = h.hints.get("length_mutation")
    job = jobdir.load_resolved(wd).job
    if any(isinstance(s, SegmentedStage) for s in h.plugin.stages(job)):
        assert hint, f"{h.plugin.name}: has a SegmentedStage, so conformance.yaml must give length_mutation"
    if hint:
        p = h.write_job(tag="len")
        wd = h.build(p)
        assert h.run(wd) == 0
        before = set(h.snapshot(wd))
        longer = get_dotted(h.base_example(), hint["path"]) * hint["factor"]
        q = h.write_job({hint["path"]: longer}, tag="len")
        h.build(q)
        assert h.run(wd) == 0
        assert set(h.snapshot(wd)) > before, "a longer length must add files (extend the run)"


def check_whitelist(h):
    base_wd, base, _ = _baseline(h)
    spec = h.plugin.outputs(jobdir.load_resolved(base_wd).job)
    keep = spec.whitelist()
    wd = h.build(h.write_job(tag="restore"))
    for rel in snapshot(base_wd, include_volatile=True):
        if rel in ("job.yaml", "job.resolved.yaml", "identity.json") or rel.startswith("inputs/"):
            continue
        if matches(rel, keep) and not matches(rel, spec.exclude):
            (wd / rel).parent.mkdir(parents=True, exist_ok=True)
            (wd / rel).write_bytes((base_wd / rel).read_bytes())
    h.clear_mock_log()
    assert h.run(wd) == 0
    assert h.mock_calls() == [], (
        f"restoring only the whitelisted files must be enough to skip everything; engine ran: {h.mock_calls()}"
    )
    expected = {k: v for k, v in base.items() if not matches(k, spec.exclude)}  # excluded files are not staged back
    assert h.snapshot(wd) == expected


def check_progress(h):
    wd = h.build(h.write_job(tag="prog"))
    names = [s.name for s in h.plugin.stages(jobdir.load_resolved(wd).job)]
    p0 = h.plugin.progress(wd)
    assert not p0.finished and p0.index == 0 and p0.stage == names[0] and p0.n_stages == len(names)
    seen = []
    assert h.run(wd, hooks=Hooks(after_stage=lambda i, s: seen.append(h.plugin.progress(wd)))) == 0
    idx = [p.index for p in seen]
    assert idx == sorted(idx), f"progress index went backwards: {idx}"
    for p in seen:
        assert p.finished or p.stage in names
        if p.done is not None and p.total:
            assert 0 <= p.done <= p.total
    done = [p.done for p in seen if p.done is not None]
    assert done == sorted(done)
    last = h.plugin.progress(wd)
    assert last.finished and last.stage is None and last.index == last.n_stages
    assert last.text().startswith("finished")


def check_staged(h, monkeypatch):
    """A job staged through scratch, killed half way and resumed by the next job in a fresh scratch folder, gives the same
    result files as an uninterrupted run in place."""
    from mdjobs.core.slurm.staging import NEVER, execute

    base_wd, base, _ = _baseline(h)
    spec = h.plugin.outputs(jobdir.load_resolved(base_wd).job)

    def staged(files):
        return {
            k: v
            for k, v in files.items()
            if not k.startswith(NEVER) and matches(k, spec.whitelist()) and not matches(k, spec.exclude)
        }

    machines = yaml.safe_load(h.machines.read_text())
    machines["testbox"]["paths"]["scratch"] = "$SCRATCH"
    h.machines.write_text(yaml.safe_dump(machines))
    wd = h.build(h.write_job({"staging.need_mb": 1}, tag="staged"))
    n_stages = len(h.plugin.stages(jobdir.load_resolved(wd).job))
    for attempt, job_id in enumerate(("101", "102")):
        monkeypatch.setenv("SLURM_JOB_ID", job_id)
        monkeypatch.setenv("SCRATCH", str(h.tmp / "scratch" / job_id))

        def hook(i, s):
            if i == n_stages // 2:
                raise SimulatedKill()

        if attempt == 0:
            with pytest.raises(SimulatedKill):
                execute(wd, hooks=Hooks(after_stage=hook), install_signals=False)
        else:
            assert execute(wd, install_signals=False) == 0
    got = {k: v for k, v in staged(h.snapshot(wd)).items() if not k.split("/")[0].isdigit()}
    assert got == staged(base)


def _models_in(annotation):
    """The pydantic models inside an annotation: Model, Model | None, list[Model], dict[str, Model], ..."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield annotation
        return
    for arg in typing.get_args(annotation):
        yield from _models_in(arg)


def _walk_defaults(model, prefix=""):
    """Dotted names of every field of `model` (and of the models nested in it) that has a default value. A field whose default
    is a model instance is represented by that model's own fields."""
    for name, f in model.model_fields.items():
        path = prefix + name
        if not f.is_required() and not isinstance(f.get_default(call_default_factory=True), BaseModel):
            yield path
        for sub in _models_in(f.annotation):
            yield from _walk_defaults(sub, path + ".")


def check_method_card(h):
    md = method_dir(h.plugin) / "METHOD.md"
    assert md.exists(), "METHOD.md missing"
    text = md.read_text()
    m = re.search(r"## Defaults and provenance\n(.*?)(\n## |\Z)", text, re.S)
    assert m, "METHOD.md has no 'Defaults and provenance' section"
    rows = {}
    for line in m.group(1).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and not set(cells[0]) <= set("-: ") and cells[0] != "field":
            rows[cells[0].strip("`")] = cells[2]
    missing = [d for d in _walk_defaults(h.plugin.config_model) if d not in rows]
    assert not missing, f"defaults missing from the METHOD.md table: {missing}"
    for field, prov in rows.items():
        assert prov.startswith(PROVENANCE), f"{field}: provenance '{prov}' must start with one of {PROVENANCE}"


def check_no_engine_in_validate_build(h, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("an external process was started during validate/build")

    h.clear_mock_log()
    monkeypatch.setattr(subprocess, "Popen", boom)
    p = h.write_job()
    loaded = h.load(p)
    jobdir.core_issues(loaded)
    jobdir.build_job(loaded)
    assert h.mock_calls() == []
