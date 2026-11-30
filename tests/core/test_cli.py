import json
import sys

import pytest
import yaml
from helpers import REPO, write_machines
from typer.testing import CliRunner

from mdjobs.cli import app

EXAMPLE = REPO / "src" / "mdjobs" / "methods" / "_template" / "examples" / "toy.yaml"
runner = CliRunner()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MDJOBS_MACHINES", str(write_machines(tmp_path)))
    monkeypatch.setenv("MDJOBS_MACHINE", "testbox")
    return tmp_path


def test_validate_ok(env):
    r = runner.invoke(app, ["validate", str(EXAMPLE)])
    assert r.exit_code == 0 and "validation OK" in r.output and "method _template" in r.output


def test_validate_refuses_a_missing_engine_capability(env, tmp_path):
    d = yaml.safe_load((tmp_path / "machines.yaml").read_text())
    d["testbox"]["engines"] = {}
    (tmp_path / "machines.yaml").write_text(yaml.safe_dump(d))
    r = runner.invoke(app, ["validate", str(EXAMPLE)])
    assert r.exit_code == 2
    assert (
        "engine-missing" in r.output
        and "needs engine 'mock'" in r.output
        and "machines.yaml:testbox.engines" in r.output
    )


def test_validate_refuses_results_to_data_on_a_machine_without_a_data_area(env, tmp_path):
    raw = yaml.safe_load(EXAMPLE.read_text())
    raw["staging"] = {"results_to": "data"}
    (tmp_path / "ex").mkdir()
    (tmp_path / "ex" / "toy_input.txt").write_text("x")
    p = tmp_path / "ex" / "toy.yaml"
    p.write_text(yaml.safe_dump(raw))
    r = runner.invoke(app, ["validate", str(p)])
    assert r.exit_code == 2 and "results-to-unavailable" in r.output


def test_validate_warns_when_the_job_names_another_machine(env, tmp_path):
    raw = yaml.safe_load(EXAMPLE.read_text())
    raw["machine"] = "csuc"
    (tmp_path / "ex").mkdir()
    (tmp_path / "ex" / "toy_input.txt").write_text("x")
    p = tmp_path / "ex" / "toy.yaml"
    p.write_text(yaml.safe_dump(raw))
    r = runner.invoke(app, ["validate", str(p)])
    assert r.exit_code == 0 and "machine-mismatch" in r.output


def test_validate_reports_a_typo_and_exits_2(env, tmp_path):
    raw = yaml.safe_load(EXAMPLE.read_text())
    raw["toy"]["prod_nss"] = 1
    (tmp_path / "ex").mkdir()
    p = tmp_path / "ex" / "toy.yaml"
    p.write_text(yaml.safe_dump(raw))
    r = runner.invoke(app, ["validate", str(p)])
    assert r.exit_code == 2 and "unknown key 'toy.prod_nss'" in r.output


def test_validate_with_no_machine_for_this_host_says_what_it_saw(tmp_path, monkeypatch):
    monkeypatch.setenv("MDJOBS_MACHINES", str(write_machines(tmp_path)))
    r = runner.invoke(app, ["validate", str(EXAMPLE)])
    assert r.exit_code == 2 and "no machine" in r.output and "testbox" in r.output


def test_build_then_run_then_rebuild(env):
    r = runner.invoke(app, ["build", str(EXAMPLE)])
    assert r.exit_code == 0 and "built" in r.output
    wd = env / "home" / "jobs" / "toy" / "rep1"
    assert (
        (wd / "identity.json").exists()
        and (wd / "inputs" / "MANIFEST.sha256").exists()
        and not (wd / "state.json").exists()
    )
    r = runner.invoke(app, ["run", str(wd)])
    assert r.exit_code == 0, r.output
    assert json.loads((wd / "state.json").read_text())["status"] == "finished"
    r = runner.invoke(app, ["build", str(EXAMPLE)])  # same identity: allowed
    assert r.exit_code == 0


def test_build_refuses_a_changed_identity_unless_force(env, tmp_path):
    runner.invoke(app, ["build", str(EXAMPLE)])
    raw = yaml.safe_load(EXAMPLE.read_text())
    raw["toy"]["seed_label"] = "other"
    (tmp_path / "ex").mkdir()
    (tmp_path / "ex" / "toy_input.txt").write_text("toy system 1\n")
    p = tmp_path / "ex" / "toy.yaml"
    p.write_text(yaml.safe_dump(raw))
    r = runner.invoke(app, ["build", str(p)])
    assert r.exit_code == 2 and "identity changed" in r.output and "seed_label" in r.output
    assert runner.invoke(app, ["build", str(p), "--force"]).exit_code == 0


def test_run_exit_code_is_propagated(env, monkeypatch):
    runner.invoke(app, ["build", str(EXAMPLE)])
    wd = env / "home" / "jobs" / "toy" / "rep1"
    monkeypatch.setenv("MOCK_FAIL_LABEL", "min")
    assert runner.invoke(app, ["run", str(wd)]).exit_code == 1


def test_run_smoke_flag(env):
    runner.invoke(app, ["build", str(EXAMPLE)])
    wd = env / "home" / "jobs" / "toy" / "rep1"
    assert runner.invoke(app, ["run", str(wd), "--smoke"]).exit_code == 0
    assert (wd / "dryrun" / "state.json").exists() and not (wd / "state.json").exists()


def test_machine_command_and_check(env, tmp_path):
    r = runner.invoke(app, ["machine"])
    assert (
        r.exit_code == 0
        and "machine: testbox" in r.output
        and "capabilities: amber, gromacs, gromacs_plumed, mock" in r.output
    )
    r = runner.invoke(app, ["machine", "--check"])
    assert r.exit_code == 1 and "MISSING" in r.output  # testbox' venv path does not exist
    (env / "home").mkdir()
    (env / "home" / "venv").mkdir()
    d = yaml.safe_load((env / "machines.yaml").read_text())
    d["testbox"]["python"]["venv"] = str(env / "home" / "venv")
    (env / "machines.yaml").write_text(yaml.safe_dump(d))
    r = runner.invoke(app, ["machine", "--check"])
    assert r.exit_code == 0 and "no engine was called" in r.output


def test_methods_lists_private_only_with_all(env):
    assert "_template" not in runner.invoke(app, ["methods"]).output
    r = runner.invoke(app, ["methods", "--all"])
    assert "_template" in r.output and "toy.yaml" in r.output and "engines=mock" in r.output


def test_dev_new_method(tmp_path):
    r = runner.invoke(
        app, ["dev", "new-method", "demo", "--engine", "mock", "--kind", "segmented", "--root", str(tmp_path)]
    )
    assert r.exit_code == 0 and "scaffolded method 'demo'" in r.output
    assert (tmp_path / "src/mdjobs/methods/demo/METHOD.md").exists()
    again = runner.invoke(app, ["dev", "new-method", "demo", "--engine", "mock", "--root", str(tmp_path)])
    assert again.exit_code == 2 and "already exists" in again.output
    bad = runner.invoke(app, ["dev", "new-method", "Bad-Name", "--engine", "mock", "--root", str(tmp_path)])
    assert bad.exit_code == 2


def test_console_module_runs_as_a_subprocess(env):
    import os
    import subprocess

    e = dict(os.environ, PYTHONPATH=str(REPO / "src"))
    cp = subprocess.run([sys.executable, "-m", "mdjobs", "methods", "--all"], env=e, capture_output=True, text=True)
    assert cp.returncode == 0 and "_template" in cp.stdout
