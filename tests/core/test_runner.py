"""The generic runner, exercised through the template method (the toy method has one stage of every runnable type)."""

import json
import signal
import threading
import time

import pytest
from helpers import Harness, SimulatedKill

from mdjobs.core import registry, stages
from mdjobs.core.errors import ExitCode
from mdjobs.core.runner import Hooks, Runner


@pytest.fixture
def h(tmp_path, monkeypatch):
    return Harness(tmp_path, registry.get("_template"), monkeypatch)


def test_log_tags_follow_the_legacy_convention(h, capsys):
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    out = capsys.readouterr().out
    for tag in ("[run ]", "[info]", "[gate]"):
        assert tag in out
    assert h.run(wd) == 0
    assert "[skip] min (done)" in capsys.readouterr().out


def test_state_json_records_stages_and_exit(h):
    wd = h.build(h.write_job())
    h.run(wd)
    s = json.loads((wd / "state.json").read_text())
    assert s["status"] == "finished" and s["last_exit"] == 0 and s["machine"] == "testbox"
    assert all(v["status"] == "done" for v in s["stages"].values()) and "prod_002" in s["stages"]


def test_files_override_state_json(h):
    """state.json is a report: deleting it changes nothing about what is skipped."""
    wd = h.build(h.write_job())
    h.run(wd)
    (wd / "state.json").unlink()
    h.clear_mock_log()
    assert h.run(wd) == 0 and h.mock_calls() == []


def test_missing_input_of_a_stage_is_reported(h):
    wd = h.build(h.write_job())
    (wd / "inputs" / "min.in").unlink()
    assert h.run(wd) == 1


def test_not_a_job_directory_exits_2(tmp_path, capsys):
    assert Runner(tmp_path, install_signals=False).run() == 2
    assert "not a built job directory" in capsys.readouterr().err


def test_hooks_see_every_completed_stage_and_a_kill_leaves_state_running(h):
    wd = h.build(h.write_job())
    seen = []

    def hook(i, s):
        seen.append(s.name)
        if i == 1:
            raise SimulatedKill()

    with pytest.raises(SimulatedKill):
        h.run(wd, hooks=Hooks(after_stage=hook))
    assert seen == ["min", "equil"]
    assert json.loads((wd / "state.json").read_text())["status"] == "running"  # like a real crash
    assert h.run(wd) == 0


def test_runner_sets_the_run_phase_only_while_running(h):
    import os

    wd = h.build(h.write_job())
    assert "MDJOBS_PHASE" not in os.environ
    h.run(wd)
    assert "MDJOBS_PHASE" not in os.environ


def test_reserved_stage_is_refused_with_exit_2(h, monkeypatch, capsys):
    plug = registry.get("_template")
    wd = h.build(h.write_job())
    monkeypatch.setattr(type(plug), "stages", lambda self, job: [stages.DriverStage(name="drv")])
    assert h.run(wd) == 2
    assert "reserved" in capsys.readouterr().err


def test_duplicate_stage_names_are_refused(h, monkeypatch, capsys):
    plug = registry.get("_template")
    wd = h.build(h.write_job())
    real = type(plug).stages
    monkeypatch.setattr(type(plug), "stages", lambda self, job: real(self, job)[:1] * 2)
    assert h.run(wd) == 2 and "duplicate stage names" in capsys.readouterr().err


def test_runaway_extension_is_stopped(h, monkeypatch, capsys):
    plug = registry.get("_template")
    wd = h.build(h.write_job())

    def always_extend(ctx):
        return stages.Extend("more", [stages.GenerateStage(name="noop", generate=lambda c: None, always_run=True)])

    monkeypatch.setattr(
        type(plug),
        "stages",
        lambda self, job: [stages.CheckStage(name="c", check=always_extend, fingerprint=lambda c: "x")],
    )
    assert h.run(wd) == 1 and "asked to extend" in capsys.readouterr().err


def test_unexpected_exception_exits_1_with_traceback(h, monkeypatch, capsys):
    plug = registry.get("_template")
    wd = h.build(h.write_job())

    def boom(ctx):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(
        type(plug), "stages", lambda self, job: [stages.GenerateStage(name="g", generate=boom, outputs=["x"])]
    )
    assert h.run(wd) == 1
    err = capsys.readouterr().err
    assert "kaboom" in err and "Traceback" in err
    assert json.loads((wd / "state.json").read_text())["status"] == "failed"


def test_engine_stage_retry_decision_reruns_with_a_new_call(h, monkeypatch):
    """The Amber box-restart pattern: on_result may answer RETRY with another call."""
    plug = registry.get("_template")
    wd = h.build(h.write_job())
    attempts = []

    def build_call(ctx):
        return ctx.engine.call("run", {"label": "retry0", "in": "inputs/min.in", "out": "r.out", "steps": 1}, ctx)

    def on_result(ctx, res, attempt):
        attempts.append(attempt)
        if attempt == 0:
            return stages.Decision.retry(
                ctx.engine.call("run", {"label": "retry1", "in": "inputs/min.in", "out": "r.out", "steps": 2}, ctx)
            )
        return stages.Decision.done()

    st = stages.EngineStage(
        name="r", build_call=build_call, marker=stages.Marker("r.done"), outputs=["r.out"], on_result=on_result
    )
    monkeypatch.setattr(type(plug), "stages", lambda self, job: [st])
    assert h.run(wd) == 0 and attempts == [0, 1] and h.mock_calls() == ["retry0", "retry1"]


def test_engine_stage_failing_decision_and_missing_output(h, monkeypatch, capsys):
    plug = registry.get("_template")
    wd = h.build(h.write_job())

    def bc(ctx):
        return ctx.engine.call("run", {"label": "x", "in": "inputs/min.in", "out": "x.out", "steps": 1}, ctx)

    st = stages.EngineStage(name="x", build_call=bc, marker=stages.Marker("x.done"), outputs=["never.out"])
    monkeypatch.setattr(type(plug), "stages", lambda self, job: [st])
    assert h.run(wd) == 1 and "did not write: never.out" in capsys.readouterr().err
    st2 = stages.EngineStage(
        name="x",
        build_call=bc,
        marker=stages.Marker("x.done"),
        outputs=["x.out"],
        on_result=lambda c, r, a: stages.Decision.fail("sanity failed: ****"),
    )
    monkeypatch.setattr(type(plug), "stages", lambda self, job: [st2])
    assert h.run(wd) == 1 and "sanity failed" in capsys.readouterr().err


def test_watchdog_kills_a_hung_engine_stage(h, monkeypatch):
    plug = registry.get("_template")
    wd = h.build(h.write_job())

    def bc(ctx):
        import sys

        return stages.EngineCall(argv=[sys.executable, "-c", "import time; time.sleep(30)"], label="hang")

    st = stages.EngineStage(
        name="hang", build_call=bc, marker=stages.Marker("hang.done"), watch=(0.1, lambda ctx, p: True)
    )
    monkeypatch.setattr(type(plug), "stages", lambda self, job: [st])
    t0 = time.time()
    assert h.run(wd) == 1 and time.time() - t0 < 20 and not (wd / "hang.done").exists()


def test_sigterm_during_a_checkpointed_stage_exits_4(h, monkeypatch, tmp_path):
    """SIGTERM is forwarded to the engine; a checkpointed stage then exits 4 (resumable), others 1."""
    plug = registry.get("_template")
    wd = h.build(h.write_job())

    def bc(ctx, resuming):
        import sys

        code = "import signal,sys,time\nsignal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\nopen('ready','w').close()\ntime.sleep(30)"
        return stages.EngineCall(argv=[sys.executable, "-c", code], label="ck")

    st = stages.CheckpointedStage(name="ck", build_call=bc, marker=stages.Marker("ck.done"))
    monkeypatch.setattr(type(plug), "stages", lambda self, job: [st])
    runner = Runner(wd, install_signals=True)

    def poke():  # handlers live in the main thread (the runner), so signal it from a helper thread
        for _ in range(200):
            if (wd / "ready").exists():
                break
            time.sleep(0.05)
        signal.raise_signal(signal.SIGTERM)

    threading.Thread(target=poke, daemon=True).start()
    t0 = time.time()
    rc = runner.run()
    assert time.time() - t0 < 15, "SIGTERM must be handled promptly, not after the engine ends (30 s sleep)"
    assert rc == ExitCode.WALLTIME and json.loads((wd / "state.json").read_text())["status"] == "interrupted"


def test_sigusr1_is_ignored_with_a_warning_until_staging_exists(h, capsys):
    wd = h.build(h.write_job())
    r = Runner(wd, install_signals=True)
    old = r._install_signals()
    try:
        signal.raise_signal(signal.SIGUSR1)
    finally:
        for s, hd in old.items():
            signal.signal(s, hd)
    assert "SIGUSR1" in capsys.readouterr().out


def test_sigterm_during_a_plain_engine_stage_exits_1(h, monkeypatch):
    """Only checkpointed stages are resumable by design: SIGTERM elsewhere is an error exit (1), recorded as 'interrupted'."""
    plug = registry.get("_template")
    wd = h.build(h.write_job())

    def bc(ctx):
        import sys

        code = "import signal,sys,time\nsignal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\nopen('ready','w').close()\ntime.sleep(30)"
        return stages.EngineCall(argv=[sys.executable, "-c", code], label="plain")

    st = stages.EngineStage(name="plain", build_call=bc, marker=stages.Marker("plain.done"))
    monkeypatch.setattr(type(plug), "stages", lambda self, job: [st])

    def poke():
        for _ in range(200):
            if (wd / "ready").exists():
                break
            time.sleep(0.05)
        signal.raise_signal(signal.SIGTERM)

    threading.Thread(target=poke, daemon=True).start()
    t0 = time.time()
    assert Runner(wd, install_signals=True).run() == ExitCode.ERROR
    assert time.time() - t0 < 15, "SIGTERM must be handled promptly, not after the engine ends (30 s sleep)"
    assert json.loads((wd / "state.json").read_text())["status"] == "interrupted"
    assert not (wd / "plain.done").exists()
