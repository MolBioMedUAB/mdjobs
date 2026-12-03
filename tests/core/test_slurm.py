"""submit.sbatch, submit/chain, the queue checks of build, status, clone and the wrapper behaviour of `mdjobs run`
(M4), against fake sbatch/squeue/sacct (tests/mocks/fake_slurm.py)."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from helpers import Harness
from typer.testing import CliRunner

from mdjobs.cli import app
from mdjobs.core import jobdir, registry
from mdjobs.core.errors import ConfigError
from mdjobs.core.slurm import sbatch
from mdjobs.core.slurm.submit import record, recorded_ids
from mdjobs.core.state import StateHandle

runner = CliRunner()


@pytest.fixture
def h(tmp_path, monkeypatch):
    return Harness(tmp_path, registry.get("_template"), monkeypatch)


def edit_machine(tmp_path: Path, **changes) -> None:
    path = tmp_path / "machines.yaml"
    d = yaml.safe_load(path.read_text())
    for key, value in changes.items():
        d["testbox"][key] = value
    path.write_text(yaml.safe_dump(d))


# ----------------------------------------------------------------------------------------------------- submit.sbatch
def test_submit_sbatch_header_modules_environment(h, tmp_path):
    edit_machine(
        tmp_path,
        slurm={"partition": "gpu", "gres": "gpu:1", "cpus_per_task": 8, "time": "24:00:00", "extra": ["--qos=long"]},
        paths={"home": str(tmp_path / "home"), "scratch": "$SCRATCH", "data": None},
        python={"modules": ["python/3.11"], "venv": "/opt/venvs/mdjobs"},
    )
    wd = h.build(h.write_job({"slurm.gpus": 2, "slurm.time": "7-00:00:00", "slurm.cpus_per_task": None}))
    text = (wd / "submit.sbatch").read_text()
    header = [x[len("#SBATCH ") :] for x in text.splitlines() if x.startswith("#SBATCH ")]
    for expected in (
        "--cpus-per-task=8",
        "--gres=gpu:2",
        "--partition=gpu",
        "--time=7-00:00:00",
        "--qos=long",
        "--signal=B:USR1@900",  # added because the machine stages through scratch
        f"--chdir={wd}",
        f"--output={wd}/logs/%x_%j.log",
    ):
        assert expected in header, expected
    assert "module load python/3.11" in text and 'source "/opt/venvs/mdjobs/bin/activate"' in text
    assert text.rstrip().endswith(f'exec mdjobs run {wd} "$@"')
    assert (wd / "logs").is_dir()


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_submit_sbatch_runs_mdjobs_with_the_arguments_and_gromacs_env(tmp_path, monkeypatch):
    h = Harness(tmp_path, registry.get("opes"), monkeypatch)
    d = yaml.safe_load((tmp_path / "machines.yaml").read_text())
    d["testbox"]["engines"]["gromacs"] |= {"env": {"PLUMED_KERNEL": "$HOME/k.so"}, "modules": ["gromacs/2026.1"]}
    d["testbox"]["engines"]["gromacs"]["ld_library_path_prepend"] = [str(tmp_path), "/no/such/folder"]
    d["testbox"]["python"] = {"modules": [], "venv": None}
    (tmp_path / "machines.yaml").write_text(yaml.safe_dump(d))
    wd = h.build(h.write_job())
    subprocess.run(["bash", "-n", str(wd / "submit.sbatch")], check=True)
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "mdjobs").write_text(
        '#!/bin/sh\necho "ARGS $*"; env | grep -E "^(PLUMED_KERNEL|GMX_MAXBACKUP|LD_LIB|MDJOBS_W)"\n'
    )
    (fake / "mdjobs").chmod(0o755)
    env = {"PATH": f"{fake}:/usr/bin:/bin", "HOME": str(tmp_path)}
    done = subprocess.run(["bash", str(wd / "submit.sbatch"), "--smoke"], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert f"ARGS run {wd} --smoke" in done.stdout
    assert f"PLUMED_KERNEL={tmp_path}/k.so" in done.stdout and "GMX_MAXBACKUP=-1" in done.stdout
    assert f"LD_LIBRARY_PATH={tmp_path}\n" in done.stdout and "MDJOBS_WRAPPER=1" in done.stdout


def test_a_hand_edited_submit_script_is_kept(h):
    p = h.write_job(tag="keep")
    wd = h.build(p)
    script = wd / sbatch.SCRIPT_NAME
    script.write_text(script.read_text().replace("--nodes=1", "--nodes=2"))
    h.build(p)
    assert "--nodes=2" in script.read_text()


# ----------------------------------------------------------------------------------------------------------- submit
def test_submit_a_chain_records_ids_and_blocks_changes_while_queued(h, slurm):
    p = h.write_job(tag="chain")
    r = runner.invoke(app, ["submit", str(p), "--chain", "3"])
    assert r.exit_code == 0, r.output
    jobs = slurm()
    assert [j["args"] for j in jobs] == [["submit.sbatch"]] * 3
    assert [j["dependency"] for j in jobs] == [None, "afterany:1001", "afterany:1002"]
    wd = h.load(p).job.workdir
    assert all(Path(j["cwd"]).resolve() == wd.resolve() for j in jobs)
    assert recorded_ids(wd) == ["1001", "1002", "1003"]
    assert json.loads((wd / "state.json").read_text())["status"] == "queued"
    again = runner.invoke(app, ["submit", str(wd)])
    assert again.exit_code == 2 and "already queued or running" in again.output
    with pytest.raises(ConfigError, match="queued or running"):
        jobdir.build_job(h.load(p), clear_stale=True)
    slurm("COMPLETED")  # the queue no longer lists them: the record is stale
    assert "the record is stale" in "".join(jobdir.build_job(h.load(p)).warnings)
    assert runner.invoke(app, ["submit", str(wd)]).exit_code == 0 and recorded_ids(wd)[-1] == "1004"


def test_submit_smoke_and_print(h, slurm):
    p = h.write_job(tag="sm")
    r = runner.invoke(app, ["submit", str(p), "--print", "--chain", "2", "--smoke"])
    assert r.exit_code == 0, r.output
    assert "sbatch --parsable submit.sbatch --smoke" in r.output and "afterany:<id of job 1>" in r.output
    assert slurm() == []
    assert runner.invoke(app, ["submit", str(p), "--smoke"]).exit_code == 0
    assert slurm()[0]["args"] == ["submit.sbatch", "--smoke"]
    state = json.loads((h.load(p).job.workdir / "state.json").read_text())
    assert state["slurm_ids"] == ["1001"] and state["status"] == "new"  # the real run is not marked queued


def test_submit_refuses_another_machine_and_reports_sbatch_errors(h, slurm, tmp_path, monkeypatch):
    p = h.write_job({"machine": "mirfakts"}, tag="m")
    r = runner.invoke(app, ["submit", str(p)])
    assert r.exit_code == 2 and "submit it there" in r.output and slurm() == []
    q = h.write_job(tag="f")
    monkeypatch.setenv("FAKE_SBATCH_FAIL", "1")
    r = runner.invoke(app, ["submit", str(q)])
    assert r.exit_code == 1 and "sbatch failed" in r.output
    assert recorded_ids(h.load(q).job.workdir) == []


def test_submit_without_sbatch_says_so(h, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    r = runner.invoke(app, ["submit", str(h.write_job(tag="no"))])
    assert r.exit_code == 1 and "sbatch not found" in r.output


# ----------------------------------------------------------------------------------------------------------- status
def test_status_table_and_json(h, slurm):
    done = h.write_job(tag="st_done")
    wd = h.build(done)
    assert h.run(wd) == 0
    queued = h.write_job(tag="st_queued")
    assert runner.invoke(app, ["submit", str(queued)]).exit_code == 0
    unbuilt = h.write_job(tag="st_new")
    r = runner.invoke(app, ["status", "--json", str(done), str(queued), str(unbuilt)])
    assert r.exit_code == 0, r.output
    rows = json.loads(r.output)
    assert [row["state"] for row in rows] == ["finished", "queued", "not built"]
    assert rows[0]["stage"] == "finished" and rows[0]["last_exit"] == 0
    assert rows[1]["slurm"] == "1001 PENDING"
    table = runner.invoke(app, ["status", str(wd.parent.parent)])
    assert table.exit_code == 0 and "SLURM" in table.output and "finished" in table.output
    slurm("FAILED")
    row = json.loads(runner.invoke(app, ["status", "--json", str(queued)]).output)[0]
    assert row["slurm"] == "1001 ended"  # testbox has no accounting


def test_status_asks_accounting_when_the_machine_has_it(h, slurm, tmp_path):
    edit_machine(tmp_path, accounting=True)
    p = h.write_job(tag="acc")
    assert runner.invoke(app, ["submit", str(p)]).exit_code == 0
    slurm("TIMEOUT")
    row = json.loads(runner.invoke(app, ["status", "--json", str(p)]).output)[0]
    assert row["slurm"] == "1001 TIMEOUT"


# ------------------------------------------------------------------------------------------------------------ clone
def test_clone_writes_one_file_per_replica(tmp_path):
    source = tmp_path / "job_rep1.yaml"
    source.write_text(
        'schema: 1\nname: abc_rep1   # the name\nmethod: gamd\nreplica: 1  # seeds\nworkdir: "{home}/x/rep{replica}"\n'
    )
    r = runner.invoke(app, ["clone", str(source), "--replica", "2-3"])
    assert r.exit_code == 0, r.output
    second = (tmp_path / "job_rep2.yaml").read_text()
    assert "name: abc_rep2   # the name" in second and "replica: 2  # seeds" in second
    assert (tmp_path / "job_rep3.yaml").is_file()
    again = runner.invoke(app, ["clone", str(source), "--replica", "3"])
    assert again.exit_code == 2 and "not overwriting" in again.output
    shared = tmp_path / "shared.yaml"
    shared.write_text("schema: 1\nname: x\nworkdir: /tmp/x\n")
    r = runner.invoke(app, ["clone", str(shared), "--replica", "2"])
    assert r.exit_code == 2 and "{replica}" in r.output


# ------------------------------------------------------------------------------------------------------- submit --rep
def test_submit_rep_builds_and_runs_that_replica(tmp_path, monkeypatch, slurm):
    h = Harness(tmp_path, registry.get("cmd"), monkeypatch)
    p = h.write_job(tag="rep")
    original = p.read_bytes()
    copy = p.with_name(f"{p.stem}_rep3.yaml")
    r = runner.invoke(app, ["submit", str(p), "--rep", "3"])
    assert r.exit_code == 0, r.output
    assert f"wrote {copy}" in r.output and p.read_bytes() == original
    wd = tmp_path / "home" / "jobs" / "rep" / "rep3"
    assert not wd.with_name("rep1").exists()
    assert (wd / "job.yaml").read_bytes() == copy.read_bytes()
    built = jobdir.load_resolved(wd)
    assert built.job.replica == 3 and built.job.workdir == wd and built.job.name.endswith("_rep3")
    assert Path(slurm()[0]["cwd"]).resolve() == wd.resolve() and recorded_ids(wd) == ["1001"]
    slurm("COMPLETED")
    assert h.run(wd) == 0
    seeds = {int(s) for f in wd.glob("*.mdin") for s in re.findall(r"\big=(\d+)", f.read_text())}
    assert seeds and all(300000 < s < 400000 for s in seeds), seeds

    again = runner.invoke(app, ["submit", str(p), "-r", "3"])  # the same copy is used again
    assert again.exit_code == 0, again.output
    assert f"using {copy}" in again.output and recorded_ids(wd) == ["1001", "1002"]


def test_submit_rep_with_print_and_smoke(h, slurm):
    p = h.write_job(tag="rp")
    r = runner.invoke(app, ["submit", str(p), "-r", "2", "--print", "--smoke"])
    assert r.exit_code == 0, r.output
    assert "sbatch --parsable submit.sbatch --smoke" in r.output and "rp/rep2" in r.output and slurm() == []
    r = runner.invoke(app, ["submit", str(p), "-r", "2", "--smoke"])
    assert r.exit_code == 0, r.output
    wd = h.load(p.with_name(f"{p.stem}_rep2.yaml")).job.workdir
    assert wd.name == "rep2" and slurm()[0]["args"] == ["submit.sbatch", "--smoke"]
    assert Path(slurm()[0]["cwd"]).resolve() == wd.resolve()


def test_submit_rep_of_the_replica_the_file_already_has_writes_no_copy(h, slurm):
    p = h.write_job({"workdir": "{home}/jobs/fixed"}, tag="same")  # no {replica} needed: nothing changes
    before = sorted(p.parent.iterdir())
    r = runner.invoke(app, ["submit", str(p), "--rep", "1"])
    assert r.exit_code == 0, r.output
    assert sorted(p.parent.iterdir()) == before and len(slurm()) == 1


def test_submit_rep_never_overwrites_another_file(h, slurm, tmp_path):
    p = h.write_job(tag="ow")
    copy = p.with_name(f"{p.stem}_rep2.yaml")
    copy.write_text("mine\n")
    r = runner.invoke(app, ["submit", str(p), "--rep", "2"])
    assert r.exit_code == 2, r.output
    assert "not overwriting" in r.output and copy.read_text() == "mine\n"
    assert not (tmp_path / "home" / "jobs" / "ow").exists() and slurm() == []

    copy.unlink()
    assert runner.invoke(app, ["submit", str(p), "--rep", "2"]).exit_code == 0
    edited = copy.read_text() + "# edited by hand\n"
    copy.write_text(edited)
    slurm("COMPLETED")
    r = runner.invoke(app, ["submit", str(p), "--rep", "2"])
    assert r.exit_code == 2 and "differs from the copy" in r.output
    assert copy.read_text() == edited and len(slurm()) == 1


def test_submit_rep_needs_replica_in_the_workdir(h, slurm, tmp_path):
    p = h.write_job({"workdir": "{home}/jobs/shared"}, tag="nr")
    before = sorted(p.parent.iterdir())
    r = runner.invoke(app, ["submit", str(p), "--rep", "2"])
    assert r.exit_code == 2 and "{replica}" in r.output
    assert sorted(p.parent.iterdir()) == before and slurm() == []
    assert not (tmp_path / "home" / "jobs").exists()


def test_submit_rep_is_refused_for_a_job_directory_and_its_job_file(h, slurm):
    p = h.write_job(tag="dir")
    wd = h.build(p)
    before = sorted(wd.iterdir())
    for rep in ("1", "2"):
        r = runner.invoke(app, ["submit", str(wd), "--rep", rep])
        assert r.exit_code == 2 and "replica is fixed" in r.output
    r = runner.invoke(app, ["submit", str(wd / "job.yaml"), "--rep", "2"])
    assert r.exit_code == 2 and "your original job file" in r.output
    assert sorted(wd.iterdir()) == before and slurm() == [] and not wd.with_name("rep2").exists()


def test_a_refused_submit_rep_leaves_no_file(h, slurm):
    other = h.write_job({"machine": "mirfakts"}, tag="om")
    invalid = h.write_job({"no_such_key": 1}, tag="bad")
    for p, message in ((other, "submit it there"), (invalid, "no_such_key")):
        before = sorted(p.parent.iterdir())
        r = runner.invoke(app, ["submit", str(p), "--rep", "2"])
        assert r.exit_code == 2 and message in r.output, r.output
        assert sorted(p.parent.iterdir()) == before
    assert slurm() == []
    assert runner.invoke(app, ["submit", str(other), "--rep", "-1"]).exit_code == 2


# -------------------------------------------------------------------------------------------------- the wrapper side
def test_walltime_is_success_for_the_wrapper_and_auto_resubmits(tmp_path, monkeypatch, slurm):
    h = Harness(tmp_path, registry.get("opes"), monkeypatch)
    wd = h.build(h.write_job({"staging.auto_resubmit": True}, tag="wt"))
    monkeypatch.setenv("MOCK_WALLTIME_UNITS", "100")
    monkeypatch.setenv("SLURM_JOB_ID", "55")
    r = runner.invoke(app, ["run", str(wd)])
    assert r.exit_code == 4, r.output  # outside the wrapper the code stays 4
    assert [j["args"] for j in slurm()] == [["submit.sbatch"]]
    assert recorded_ids(wd) == ["55", "1001"]
    monkeypatch.setenv("MDJOBS_WRAPPER", "1")
    r = runner.invoke(app, ["run", str(wd)])
    assert r.exit_code == 0 and "reported to SLURM as success" in r.output
    assert len(slurm()) == 1  # a job is already waiting: no second resubmission
    assert json.loads((wd / "state.json").read_text())["last_exit"] == 4


# ------------------------------------------------------------------------------------------ when the queue cannot be asked
def test_nothing_is_submitted_or_rebuilt_while_squeue_does_not_answer(h, slurm, monkeypatch):
    p = h.write_job(tag="sq")
    assert runner.invoke(app, ["submit", str(p)]).exit_code == 0
    slurm("COMPLETED")
    monkeypatch.setenv("FAKE_SQUEUE_FAIL", "1")
    wd = h.load(p).job.workdir
    r = runner.invoke(app, ["submit", str(wd)])
    assert r.exit_code == 2 and "squeue cannot be asked" in r.output and len(slurm()) == 1
    with pytest.raises(ConfigError, match="squeue cannot be asked"):
        jobdir.build_job(h.load(p))
    jobdir.build_job(h.load(p), clear_stale=True)  # after checking by hand


def test_a_workdir_with_spaces_is_refused(h):
    p = h.write_job({"workdir": "{home}/jobs/with space/rep1"}, tag="sp")
    with pytest.raises(ConfigError, match="spaces"):
        jobdir.build_job(h.load(p))


def test_saving_state_keeps_ids_recorded_meanwhile(tmp_path):
    first = StateHandle(tmp_path / "state.json")
    first.data["slurm_ids"] = ["1"]
    first.save()
    running = StateHandle(tmp_path / "state.json")  # the job holds the state in memory
    record(tmp_path, "2", smoke=False)  # submit --chain records the next id
    running.set_status("running")
    assert recorded_ids(tmp_path) == ["1", "2"]
