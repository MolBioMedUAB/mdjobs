"""Scenarios of the template method on the mock engine: every exit code and stage type of the generic runner."""

import json

import pytest
from helpers import Harness

from mdjobs.core import jobdir, registry
from mdjobs.core.errors import ConfigError


@pytest.fixture
def h(tmp_path, monkeypatch):
    return Harness(tmp_path, registry.get("_template"), monkeypatch)


def state(wd):
    return json.loads((wd / "state.json").read_text())


def test_gate_stop_exits_3_and_is_cached(h, capsys):
    wd = h.build(h.write_job({"toy.prod_units": 2, "toy.gate_extend_units": 0}))
    assert h.run(wd) == 3
    assert state(wd)["verdicts"]["gate"]["verdict"] == "stop" and state(wd)["last_exit"] == 3
    assert not (wd / "long.done").exists(), "the stage after a failed gate must not start"
    h.clear_mock_log()
    assert h.run(wd) == 3  # a chained job exits 3 at once ...
    assert h.mock_calls() == []  # ... without running anything
    assert "stored verdict STOP" in capsys.readouterr().out


def test_gate_verdict_is_reevaluated_when_the_settings_change(h):
    wd = h.build(h.write_job({"toy.prod_units": 2, "toy.gate_extend_units": 0}, tag="g"))
    assert h.run(wd) == 3
    h.build(
        h.write_job({"toy.prod_units": 2, "toy.gate_extend_units": 2}, tag="g")
    )  # same identity, gate may now extend
    assert h.run(wd) == 0
    assert (wd / "prod_002.done").exists() and (wd / "long.done").exists()


def test_gate_extends_production(h, capsys):
    wd = h.build(h.write_job({"toy.prod_units": 2}))  # 1 segment of 2 units; the gate wants 4
    assert h.run(wd) == 0
    assert (wd / "prod_002.done").exists() and not (wd / "prod_003.done").exists()
    out = capsys.readouterr().out
    assert "EXTEND" in out and "PASS 4 units" in out


def test_probe_falls_back_to_the_next_candidate(h, monkeypatch):
    monkeypatch.setenv("MOCK_REJECT_VARIANTS", "A")
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    assert (wd / "variant.txt").read_text().strip() == "B"
    assert h.mock_calls().count("probe_A") == 1 and h.mock_calls().count("probe_B") == 1


def test_probe_with_no_working_candidate_fails(h, monkeypatch):
    monkeypatch.setenv("MOCK_REJECT_VARIANTS", "A,B")
    wd = h.build(h.write_job())
    assert h.run(wd) == 1
    assert state(wd)["stages"]["probe"]["status"] == "failed" or state(wd)["status"] == "failed"


def test_walltime_stop_exits_4_and_resumes(h, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_WALLTIME_UNITS", "100")  # long = 300 steps -> three calls
    wd = h.build(h.write_job())
    assert h.run(wd) == 4 and not (wd / "long.done").exists()
    assert state(wd)["status"] == "walltime"
    assert h.run(wd) == 4
    assert h.run(wd) == 0 and (wd / "long.done").exists()
    calls = [c for c in h.mock_calls() if c == "long"]
    assert len(calls) == 3
    argvs = [json.loads(line)["argv"] for line in h.mock_log.read_text().splitlines() if '"long"' in line]
    assert "--resume" not in argvs[0] and "--resume" in argvs[1] and "--resume" in argvs[2]


def test_engine_failure_exits_1_and_says_where(h, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_FAIL_LABEL", "equil")
    wd = h.build(h.write_job())
    assert h.run(wd) == 1
    err = capsys.readouterr().err
    assert "equil" in err and "rc=1" in err and "equil.log" in err
    assert (wd / "min.done").exists() and not (wd / "equil.done").exists()
    monkeypatch.delenv("MOCK_FAIL_LABEL")
    assert h.run(wd) == 0  # resumes at the failed stage


def test_rerun_skips_everything(h):
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    h.clear_mock_log()
    assert h.run(wd) == 0 and h.mock_calls() == []


def test_smoke_run_stays_in_dryrun(h):
    wd = h.build(h.write_job())
    assert h.run(wd, smoke=True) == 0
    assert (wd / "dryrun" / "prod_001.done").exists() and not (wd / "dryrun" / "prod_002.done").exists()
    assert not (wd / "min.done").exists() and not (wd / "state.json").exists(), "a smoke run never touches the real run"
    assert state(wd / "dryrun")["status"] == "finished"


def test_hand_edited_input_is_used_and_warned(h, capsys):
    wd = h.build(h.write_job())
    f = wd / "inputs" / "prod.in"
    f.write_text(f.read_text() + "# edited by hand\n")
    assert h.run(wd) == 0
    assert "[warn] hand-edited: inputs/prod.in" in capsys.readouterr().out
    assert "edited by hand" not in (wd / "prod_001.out").read_text()  # (digest differs from a pristine run)
    pristine = h.build(h.write_job(tag="pristine"))
    h.run(pristine)
    assert (wd / "prod_001.out").read_text() != (pristine / "prod_001.out").read_text()


def test_rebuild_keeps_hand_edits_and_force_replaces_them(h, capsys):
    p = h.write_job({"toy.steps_per_unit": 100}, tag="rb")
    wd = h.build(p)
    f = wd / "inputs" / "prod.in"
    f.write_text("# my edit\n")
    h.build(p)  # same job again: nothing to refresh, the edit stays
    assert f.read_text() == "# my edit\n"
    q = h.write_job(
        {"toy.prod_units": 8}, tag="rb"
    )  # same identity, other length: rendered inputs identical -> edit kept
    h.build(q)
    assert f.read_text() == "# my edit\n"
    h.build(q, force=True)  # force: replaced, with a copy of the edit
    assert f.read_text() != "# my edit\n"
    assert any(p.read_text() == "# my edit\n" for p in (wd / ".replaced" / "inputs").iterdir())


def test_build_refuses_a_running_job_even_with_force(h):
    p = h.write_job(tag="busy")
    wd = h.build(p)
    (wd / "state.json").write_text(json.dumps({"version": 1, "status": "queued", "stages": {}, "verdicts": {}}))
    with pytest.raises(ConfigError, match="queued or running"):
        h.build(p, force=True)


def test_build_refuses_a_foreign_nonempty_directory(h, tmp_path):
    p = h.write_job(tag="foreign")
    loaded = h.load(p)
    loaded.job.workdir.mkdir(parents=True)
    (loaded.job.workdir / "precious.dat").write_text("x")
    with pytest.raises(ConfigError, match="not empty"):
        jobdir.build_job(loaded)
    jobdir.build_job(loaded, force=True)
    assert (loaded.job.workdir / "precious.dat").read_text() == "x", "--force never deletes user files"


def test_seeds_follow_the_replica_formula(h):
    p = h.write_job({"replica": 3}, tag="rep3")
    wd = h.build(p)
    assert h.run(wd) == 0
    assert "seed=300001" in (wd / "min.out").read_text() and "seed=300002" in (wd / "equil.out").read_text()
