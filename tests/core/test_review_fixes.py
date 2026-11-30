"""Regression tests for the findings of the M0 code review (docs/PROGRESS.md "M0 review"). The number in each name is
the finding it covers."""

import json
import shutil
import signal
import sys
import time

import checks
import pytest
import yaml
from helpers import Harness, SimulatedKill, snapshot
from pydantic import BaseModel

from mdjobs.core import identity, jobdir, proc, registry, stages
from mdjobs.core.errors import ConfigError, ExitCode
from mdjobs.core.proc import EngineCall, run_command
from mdjobs.core.runner import Hooks
from mdjobs.core.state import RUN_LOCK, SMOKE_LOCK, RunLock, lock_held
from mdjobs.engines.mock import MockAdapter
from mdjobs.scaffold import scaffold


@pytest.fixture
def h(tmp_path, monkeypatch):
    return Harness(tmp_path, registry.get("_template"), monkeypatch)


def use_stages(monkeypatch, stage_list):
    monkeypatch.setattr(type(registry.get("_template")), "stages", lambda self, job: list(stage_list))


def engine_stage(name, **kw):
    def build_call(ctx):
        return ctx.engine.call("run", {"label": name, "in": "inputs/min.in", "out": f"{name}.out", "steps": 1}, ctx)

    return stages.EngineStage(name=name, build_call=build_call, marker=stages.Marker(f"{name}.done"), **kw)


def state(wd):
    return json.loads((wd / "state.json").read_text())


# ------------------------------------------------------------------------------------------ 2: GenerateStage(always_run)
def test_02_always_run_generate_counts_as_done_and_reruns_only_while_work_remains(h, monkeypatch):
    wd = h.build(h.write_job())

    def generate(ctx):
        p = ctx.path("gen.txt")
        p.write_text(str(int(p.read_text()) + 1) if p.exists() else "1")

    gen = stages.GenerateStage(name="gen", generate=generate, outputs=["gen.txt"], always_run=True)
    use_stages(monkeypatch, [gen, engine_stage("later")])
    monkeypatch.setenv("MOCK_FAIL_LABEL", "later")
    assert h.run(wd) == 1 and (wd / "gen.txt").read_text() == "1"
    monkeypatch.delenv("MOCK_FAIL_LABEL")
    assert h.run(wd) == 0 and (wd / "gen.txt").read_text() == "2", "regenerated: the later stage still had work"
    assert jobdir.stage_status(wd) == [("gen", True), ("later", True)]
    assert registry.get("_template").progress(wd).finished
    assert h.run(wd) == 0 and (wd / "gen.txt").read_text() == "2", "nothing left to do: not regenerated"


# ------------------------------------------------------------------------------------------ 3: adapter env
def test_03_adapter_env_reaches_the_engine_and_the_call_overrides_it(h, monkeypatch):
    wd = h.build(h.write_job())
    monkeypatch.setattr(MockAdapter, "env", lambda self: {"FROM_ADAPTER": "adapter", "BOTH": "adapter"})

    def build_call(ctx):
        code = "import os; print(os.environ.get('FROM_ADAPTER'), os.environ.get('BOTH'))"
        return EngineCall(argv=[sys.executable, "-c", code], stdout="env.log", env={"BOTH": "call"}, label="env")

    use_stages(monkeypatch, [stages.EngineStage(name="env", build_call=build_call, marker=stages.Marker("env.done"))])
    assert h.run(wd) == 0
    assert (wd / "env.log").read_text().split() == ["adapter", "call"]


# ------------------------------------------------------------------------------------------ 4: backups of job.yaml
def test_04_hand_edited_core_files_are_backed_up_before_a_rebuild(h, capsys):
    p = h.write_job(tag="b")
    wd = h.build(p)
    for name in ("job.yaml", "job.resolved.yaml"):
        (wd / name).write_text("# my note\n" + (wd / name).read_text())
    h.build(h.write_job({"toy.prod_units": 8}, tag="b"))
    for name in ("job.yaml", "job.resolved.yaml"):
        assert "# my note" not in (wd / name).read_text()
        backups = list((wd / ".replaced").glob(f"{name}.*"))
        assert len(backups) == 1 and backups[0].read_text().startswith("# my note\n")
    assert "copy saved as .replaced/job.yaml." in capsys.readouterr().out


def test_04_untouched_core_files_are_not_backed_up(h):
    wd = h.build(h.write_job(tag="b"))
    h.build(h.write_job({"toy.prod_units": 8}, tag="b"))  # the YAML changed, nobody edited the job directory
    assert not (wd / ".replaced").exists()


def test_04_foreign_job_yaml_is_backed_up_with_force(h):
    p = h.write_job(tag="f")
    wd = h.load(p).job.workdir
    wd.mkdir(parents=True)
    (wd / "job.yaml").write_text("someone else's file\n")
    h.build(p, force=True)
    assert [b.read_text() for b in (wd / ".replaced").glob("job.yaml.*")] == ["someone else's file\n"]


def test_04_run_says_that_an_edited_job_yaml_needs_a_rebuild(h, capsys):
    wd = h.build(h.write_job())
    (wd / "job.yaml").write_text((wd / "job.yaml").read_text() + "# edit\n")
    assert h.run(wd) == 0
    assert "hand-edited: job.yaml" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------ 6: one runner per directory
def test_06_a_second_run_is_refused_and_changes_nothing(h, capsys):
    wd = h.build(h.write_job())
    other = RunLock(wd / RUN_LOCK)
    assert other.acquire()
    h.clear_mock_log()
    try:
        assert h.run(wd) == ExitCode.ERROR
    finally:
        other.release()
    assert "another `mdjobs run` is working" in capsys.readouterr().err
    assert h.mock_calls() == [] and not (wd / "state.json").exists()
    assert h.run(wd) == 0


def test_06_build_refuses_while_a_run_holds_the_lock_even_with_force(h):
    p = h.write_job()
    wd = h.build(p)
    for name in (RUN_LOCK, SMOKE_LOCK):
        other = RunLock(wd / name)
        assert other.acquire()
        try:
            with pytest.raises(ConfigError, match="queued or running"):
                h.build(p, force=True)
        finally:
            other.release()
    h.build(p)


def test_06_the_lock_is_released_after_a_run_and_after_a_crash(h):
    wd = h.build(h.write_job())

    def die(i, stage):
        raise SimulatedKill()

    with pytest.raises(SimulatedKill):
        h.run(wd, hooks=Hooks(after_stage=die))
    assert not lock_held(wd / RUN_LOCK)
    assert h.run(wd) == 0 and not lock_held(wd / RUN_LOCK)


def test_06_state_is_running_before_preflight_and_failed_if_preflight_fails(h, monkeypatch):
    wd = h.build(h.write_job())
    seen = []

    def preflight(self, ctx):
        seen.append((state(ctx.workdir)["status"], lock_held(ctx.jobdir / RUN_LOCK)))
        raise RuntimeError("engine does not start")

    monkeypatch.setattr(MockAdapter, "preflight", preflight)
    assert h.run(wd) == 1
    assert seen == [("running", True)] and state(wd)["status"] == "failed"


# ------------------------------------------------------------------------------------------ 7: smoke
def test_07_smoke_never_rewrites_the_real_identity(h):
    wd = h.build(h.write_job())
    stored = identity.read_identity(wd)
    stored["fields"]["seed_label"] = "older"
    identity.write_identity(wd, stored)
    before = (wd / "identity.json").read_bytes()
    assert h.run(wd, smoke=True) == 2
    assert h.run(wd, smoke=True, allow=True) == 0
    assert (wd / "identity.json").read_bytes() == before


def test_07_every_smoke_run_is_fresh_and_keeps_the_previous_one(h):
    wd = h.build(h.write_job())
    assert h.run(wd, smoke=True) == 0
    inp = wd / "inputs" / "min.in"
    inp.write_text(inp.read_text() + "# fix\n")
    h.clear_mock_log()
    assert h.run(wd, smoke=True) == 0
    assert "min" in h.mock_calls(), "the second smoke run must run the engine again"
    assert "# fix" in (wd / "dryrun" / "inputs" / "min.in").read_text()
    assert (wd / ".replaced" / "dryrun-1" / "min.done").exists()
    assert "# fix" not in (wd / ".replaced" / "dryrun-1" / "inputs" / "min.in").read_text()
    assert h.run(wd, smoke=True) == 0 and (wd / ".replaced" / "dryrun-2").is_dir()


# ------------------------------------------------------------------------------------------ 8: unset $VAR in placeholders
def test_08_unset_variable_in_a_placeholder_is_refused(h, monkeypatch, tmp_path):
    monkeypatch.delenv("MDJ_TEST_DATA", raising=False)
    d = yaml.safe_load(h.machines.read_text())
    d["testbox"]["paths"]["data"] = "$MDJ_TEST_DATA"
    h.machines.write_text(yaml.safe_dump(d))
    p = h.write_job({"workdir": "{data}/x"})
    raw = yaml.safe_load(p.read_text())
    raw["workdir"] = "{data}/x"
    p.write_text(yaml.safe_dump(raw))
    with pytest.raises(ConfigError, match=r"MDJ_TEST_DATA is not set \(machine 'testbox', paths.data\)"):
        h.load(p)
    assert not list(p.parent.glob("$*")), "no literal $VAR folder"
    monkeypatch.setenv("MDJ_TEST_DATA", str(tmp_path / "data"))
    assert h.load(p).job.workdir == tmp_path / "data" / "x"


# ------------------------------------------------------------------------------------------ 9: snapshot
def test_09_snapshot_keeps_declared_logs_and_dot_files(tmp_path):
    for name in ("a.gamd.log", "engine.log", ".prod_done", ".mdjobs.lock", "r.out", "commands.log"):
        (tmp_path / name).write_text("x")
    assert set(snapshot(tmp_path)) == {"r.out"}
    assert set(snapshot(tmp_path, keep=["*.gamd.log", ".prod_done", "*"])) == {
        "r.out",
        "a.gamd.log",
        "engine.log",
        ".prod_done",
    }


# ------------------------------------------------------------------------------------------ 10: conformance strictness
class _Inner(BaseModel):
    a: int = 1


class _Outer(BaseModel):
    optional: _Inner | None = None
    listed: list[_Inner] = []
    block: _Inner = _Inner()


def test_10_defaults_inside_optional_and_list_models_are_walked():
    assert list(checks._walk_defaults(_Outer)) == ["optional", "optional.a", "listed", "listed.a", "block.a"]


@pytest.mark.parametrize("hint", ["identity_mutation", "length_mutation"])
def test_10_missing_conformance_hints_fail(h, hint):
    del h.hints[hint]
    with pytest.raises(AssertionError, match=hint):
        checks.check_identity(h)


# ------------------------------------------------------------------------------------------ 11: watchdog exceptions
def test_11_an_exception_in_the_watchdog_is_logged_and_watching_continues(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(proc.PHASE_ENV, proc.PHASE_RUN)
    calls = []

    def watch(p):
        calls.append(1)
        if len(calls) < 3:
            raise FileNotFoundError("NAME.out not there yet")
        return True

    call = EngineCall(argv=[sys.executable, "-c", "import time; time.sleep(30)"], label="w")
    res = run_command(call, rundir=tmp_path, watch=(0.05, watch))
    assert res.killed_by_watch and len(calls) == 3
    assert capsys.readouterr().out.count("watchdog check failed") == 1, "the same error is reported once"


# ------------------------------------------------------------------------------------------ 12: stop requests
def stop_after(monkeypatch, label):
    real = stages.StageContext.run

    def run(self, call, **kw):
        res = real(self, call, **kw)
        if call.label == label:
            self.stop_requested, self.stop_signal = True, signal.SIGTERM
        return res

    monkeypatch.setattr(stages.StageContext, "run", run)


def test_12_no_further_segment_is_started_after_a_stop_request(h, monkeypatch):
    wd = h.build(h.write_job())
    stop_after(monkeypatch, "prod_001")
    h.clear_mock_log()
    assert h.run(wd) == 1
    assert h.mock_calls()[-1] == "prod_001", h.mock_calls()
    assert state(wd)["status"] == "interrupted"


@pytest.mark.parametrize("kind", ["engine", "probe", "checkpointed", "retry"])
def test_12_no_engine_is_started_once_a_stop_is_requested(h, monkeypatch, kind):
    wd = h.build(h.write_job())
    launched = []
    monkeypatch.setattr(stages.StageContext, "run", lambda self, call, **kw: launched.append(call))
    rj = jobdir.load_resolved(wd)
    ctx = jobdir.make_context(rj, engines={"mock": MockAdapter(rj.machine)})
    ctx.stop_requested, ctx.stop_signal = True, signal.SIGTERM
    call = EngineCall(argv=["x"], label="x")
    st = {
        "engine": engine_stage("e"),
        "retry": engine_stage("r"),
        "probe": stages.ProbeStage(name="p", candidates=["A"], try_candidate=lambda c, v: c.run(call), result_file="v"),
        "checkpointed": stages.CheckpointedStage(
            name="c", build_call=lambda c, r: call, marker=stages.Marker("c.done")
        ),
    }[kind]
    res = st.run(ctx)
    assert res.status is stages.Status.INTERRUPTED and launched == []
    assert res.exit_code == (4 if kind == "checkpointed" else 1)


def test_12_a_signal_that_arrived_before_the_child_existed_is_delivered(tmp_path, monkeypatch):
    monkeypatch.setenv(proc.PHASE_ENV, proc.PHASE_RUN)
    call = EngineCall(argv=[sys.executable, "-c", "import time; time.sleep(30)"], label="late")
    t0 = time.time()
    res = run_command(call, rundir=tmp_path, stop_signal=lambda: signal.SIGTERM)
    assert res.signal_received == signal.SIGTERM and time.time() - t0 < 15


def test_12_forward_signal_does_not_deadlock_while_the_lock_is_held():
    with proc._current_lock:  # as when the handler interrupts run_command inside its critical section
        assert proc.forward_signal(signal.SIGTERM) is False


# ------------------------------------------------------------------------------------------ 13: atomic install
def rerender(monkeypatch):
    """Every rendered input changes (its header names the method version) while the identity stays the same."""
    monkeypatch.setattr(type(registry.get("_template")), "version", "9.9")


def test_13_an_interrupted_build_leaves_whole_files_and_can_be_repeated(h, monkeypatch):
    p = h.write_job(tag="a")
    wd = h.build(p)
    old = {f.name: f.read_text() for f in (wd / "inputs").glob("*.in")}
    rerender(monkeypatch)
    real, calls = shutil.copyfile, []

    def failing(src, dst, **kw):
        calls.append(dst)
        if len(calls) == 2:
            with open(dst, "w") as fh:
                fh.write("trunc")
            raise OSError("quota exceeded")
        return real(src, dst, **kw)

    monkeypatch.setattr(shutil, "copyfile", failing)
    with pytest.raises(OSError, match="quota"):
        h.build(p)
    for f in (wd / "inputs").glob("*.in"):
        assert f.read_text() in (old[f.name], old[f.name].replace("v0.1", "v9.9")), f"{f.name} is truncated"
    assert not list(wd.rglob("*.tmp"))
    assert identity.hand_edited(wd) == [], "every installed file is already in the manifest"
    monkeypatch.setattr(shutil, "copyfile", real)
    h.build(p)
    assert all("v9.9" in f.read_text() for f in (wd / "inputs").glob("*.in"))
    assert not (wd / ".replaced" / "inputs").exists(), "nothing was mistaken for a hand edit"


def test_13_replacing_an_input_keeps_its_permissions(h, monkeypatch):
    p = h.write_job(tag="a")
    wd = h.build(p)
    f = wd / "inputs" / "min.in"
    f.chmod(0o750)
    rerender(monkeypatch)
    h.build(p)
    assert "v9.9" in f.read_text() and f.stat().st_mode & 0o777 == 0o750


# ------------------------------------------------------------------------------------------ 14: scaffold
def test_14_scaffold_never_overwrites_an_existing_test_file(tmp_path):
    stub = tmp_path / "tests" / "methods" / "zz" / "test_zz_scenarios.py"
    stub.parent.mkdir(parents=True)
    stub.write_text("# precious\n")
    with pytest.raises(ConfigError, match="already exists"):
        scaffold("zz", "mock", "all", tmp_path)
    assert stub.read_text() == "# precious\n"
    assert not (tmp_path / "src").exists(), "nothing was written"


# ------------------------------------------------------------------------------------------ 1: short segments (user decision)
def test_01_a_short_segment_is_not_completed_but_the_true_length_is_reported(h, capsys):
    plug = registry.get("_template")
    wd = h.build(h.write_job({"toy.prod_units": 5}, tag="s"))
    assert h.run(wd) == 0
    assert state(wd)["stages"]["prod_003"]["length"] == 1
    assert plug.progress(wd).done == 5
    capsys.readouterr()
    h.build(h.write_job({"toy.prod_units": 6}, tag="s"))
    h.clear_mock_log()
    assert h.run(wd) == 0 and h.mock_calls() == [], "legacy parity: the finished short segment is not run again"
    out = capsys.readouterr().out
    assert "prod_003 was run with 1 of 2" in out and "requested 6, simulated 5" in out
    p = plug.progress(wd)
    assert (p.done, p.total) == (5, 6)
    h.build(h.write_job({"toy.prod_units": 8}, tag="s"))
    assert h.run(wd) == 0 and h.mock_calls() == ["prod_004"]
    assert plug.progress(wd).done == 7


def test_01_no_warning_for_a_run_whose_segments_have_the_wanted_length(h, capsys):
    wd = h.build(h.write_job({"toy.prod_units": 5}))
    assert h.run(wd) == 0 and h.run(wd) == 0
    assert "legacy behaviour" not in capsys.readouterr().out


# ------------------------------------------------------------------------------------------ 4: --force moves the old run aside
def test_04_force_over_another_identity_moves_the_old_run_aside(h):
    p = h.write_job(tag="m")
    wd = h.build(p)
    assert h.run(wd) == 0
    (wd / "notes.txt").write_text("mine")
    old_prod = (wd / "prod_001.out").read_bytes()
    old_input = (wd / "inputs" / "min.in").read_text()
    q = h.write_job({"toy.seed_label": "other"}, tag="m")
    with pytest.raises(ConfigError, match="identity changed"):
        h.build(q)
    h.build(q, force=True)
    moved = wd / ".replaced" / "run-1"
    assert (moved / "prod_001.out").read_bytes() == old_prod and (moved / "prod_001.done").exists()
    assert (moved / "inputs" / "min.in").read_text() == old_input and (moved / "state.json").exists()
    assert (moved / "identity.json").exists() and (moved / "notes.txt").read_text() == "mine"
    assert not (wd / "prod_001.done").exists() and not (wd / "state.json").exists()
    h.clear_mock_log()
    assert h.run(wd) == 0 and "min" in h.mock_calls() and "prod_001" in h.mock_calls()
    assert (wd / "prod_001.out").read_bytes() != old_prod
    h.build(h.write_job({"toy.seed_label": "third"}, tag="m"), force=True)
    assert (wd / ".replaced" / "run-2" / "prod_001.out").exists() and (moved / "prod_001.out").read_bytes() == old_prod


def test_04_force_with_the_same_identity_moves_nothing(h):
    p = h.write_job(tag="m")
    wd = h.build(p)
    assert h.run(wd) == 0
    h.build(p, force=True)
    assert (wd / "prod_001.done").exists() and not (wd / ".replaced").exists()


def test_04_force_refuses_to_move_the_jobs_own_inputs(h):
    p = h.write_job(tag="m")
    wd = h.build(p)
    inside = wd / "own_input.txt"
    inside.write_text("a")
    with pytest.raises(ConfigError, match="live inside this directory"):
        h.build(h.write_job({"system.input": str(inside)}, tag="m"), force=True)
    assert (wd / "identity.json").exists() and inside.exists() and not (wd / ".replaced").exists()


def test_04_a_job_yaml_kept_inside_the_job_directory_is_not_moved(h):
    p = h.write_job(tag="m")
    wd = h.build(p)
    raw = yaml.safe_load(p.read_text())
    raw["toy"]["seed_label"] = "other"
    raw["system"]["input"] = str(p.parent / "toy_input.txt")
    own = wd / "mine.yaml"
    own.write_text(yaml.safe_dump(raw))
    h.build(own, force=True)
    assert own.exists() and not (wd / ".replaced" / "run-1" / "mine.yaml").exists()


# ------------------------------------------------------------------------------------------ 5: --clear-stale
def stale(wd, status="running"):
    record = {"version": 1, "status": status, "host": "some-compute-node", "pid": 1, "stages": {}, "verdicts": {}}
    (wd / "state.json").write_text(json.dumps(record))


@pytest.mark.parametrize("status", ["running", "queued"])
def test_05_clear_stale_overrides_a_leftover_record(h, status):
    p = h.write_job()
    wd = h.build(p)
    stale(wd, status)
    with pytest.raises(ConfigError, match="--clear-stale"):
        h.build(p, force=True)
    before = (wd / "state.json").read_bytes()
    rep = jobdir.build_job(h.load(p), clear_stale=True)
    assert any("--clear-stale" in w for w in rep.warnings)
    assert (wd / "state.json").read_bytes() == before, "build does not write state.json"


def test_05_clear_stale_never_overrides_a_held_lock(h):
    p = h.write_job()
    wd = h.build(p)
    stale(wd)
    lock = RunLock(wd / RUN_LOCK)
    assert lock.acquire()
    try:
        with pytest.raises(ConfigError, match="holds .mdjobs.lock"):
            jobdir.build_job(h.load(p), clear_stale=True)
    finally:
        lock.release()


def test_05_cli_flag(h):
    from typer.testing import CliRunner

    from mdjobs.cli import app

    p = h.write_job()
    wd = h.build(p)
    stale(wd)
    assert CliRunner().invoke(app, ["build", str(p)]).exit_code == 2
    r = CliRunner().invoke(app, ["build", str(p), "--clear-stale"])
    assert r.exit_code == 0 and "--clear-stale" in r.output


# ------------------------------------------------------------------------------------------ 11: watch(ctx, proc)
def test_11_the_watch_callback_gets_the_context_of_the_run(h, monkeypatch):
    wd = h.build(h.write_job())
    seen = []

    def build_call(ctx):
        return EngineCall(argv=[sys.executable, "-c", "import time; time.sleep(30)"], label="w")

    def watch(ctx, process):
        seen.append((ctx.workdir.name, process.pid > 0))
        return True

    st = stages.EngineStage(name="w", build_call=build_call, marker=stages.Marker("w.done"), watch=(0.05, watch))
    use_stages(monkeypatch, [st])
    assert h.run(wd, smoke=True) == 1 and seen[0] == ("dryrun", True)
