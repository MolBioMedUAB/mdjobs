"""Staging through scratch (M4): copy in, restore, sync, archive, SIGUSR1, the space test and the files a run removes."""

import json
import signal
from pathlib import Path

import pytest
import yaml
from helpers import Harness, SimulatedKill, matches

from mdjobs.core import jobdir, registry
from mdjobs.core.errors import ConfigError, MdjobsError
from mdjobs.core.runner import Hooks
from mdjobs.core.slurm import staging
from mdjobs.core.slurm.staging import NEVER, execute
from mdjobs.core.status import describe


def staged_harness(tmp_path: Path, monkeypatch, method: str = "_template") -> Harness:
    h = Harness(tmp_path, registry.get(method), monkeypatch)
    path = tmp_path / "machines.yaml"
    d = yaml.safe_load(path.read_text())
    d["testbox"]["paths"] |= {"scratch": "$SCRATCH", "data": str(tmp_path / "data")}
    d["testbox"]["staging"] = {"results_to": "home"}  # the default (data, as paths.data is set) has its own test
    path.write_text(yaml.safe_dump(d))
    return h


def in_job(monkeypatch, tmp_path: Path, job_id: int) -> Path:
    scratch = tmp_path / "scratch" / str(job_id)  # per-job scratch, as on most clusters
    monkeypatch.setenv("SLURM_JOB_ID", str(job_id))
    monkeypatch.setenv("SCRATCH", str(scratch))
    return scratch


def staged(rel: str, spec) -> bool:
    return (
        rel != "state.json"
        and not rel.startswith(NEVER)
        and matches(rel, spec.whitelist())
        and not matches(rel, spec.exclude)
    )


def run(wd: Path, **kw) -> int:
    return execute(wd, install_signals=False, **kw)


def test_a_staged_run_works_in_scratch_and_brings_the_results_back(tmp_path, monkeypatch, capsys):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1}))
    scratch = in_job(monkeypatch, tmp_path, 7)
    assert run(wd) == 0
    spec = h.plugin.outputs(h.load(h.tmp / "j1" / h.example).job)
    assert (scratch / "job.resolved.yaml").is_file()
    produced = [p.relative_to(scratch).as_posix() for p in scratch.rglob("*") if p.is_file()]
    expected = [r for r in produced if staged(r, spec)]
    assert expected and all((wd / r).is_file() for r in expected), expected
    assert (wd / "7" / "state.json").is_file()  # the full copy, in a folder named after the job id
    state = json.loads((wd / "state.json").read_text())
    assert state["status"] == "finished" and state["slurm_ids"] == ["7"]
    assert not (wd / ".space_test_7").exists()
    assert "hand-edited" not in capsys.readouterr().out


def test_results_to_data(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1, "staging.results_to": "data", "staging.archive_to": "none"}))
    in_job(monkeypatch, tmp_path, 8)
    assert run(wd) == 0
    results = tmp_path / "data" / wd.relative_to((tmp_path / "home").resolve())
    assert (results / "state.json").is_file() and not (results / "8").exists()
    assert json.loads((wd / "state.json").read_text())["status"] == "finished"  # `status` still sees it
    h.clear_mock_log()
    in_job(monkeypatch, tmp_path, 9)
    assert run(wd) == 0 and h.mock_calls() == []  # restored from data: nothing to do


@pytest.mark.parametrize("data, chosen", [(True, "data"), (False, "home")])
def test_default_results_folder_is_data_when_the_machine_has_one(tmp_path, monkeypatch, data, chosen):
    h = staged_harness(tmp_path, monkeypatch)
    path = tmp_path / "machines.yaml"
    d = yaml.safe_load(path.read_text())
    del d["testbox"]["staging"]
    if not data:
        d["testbox"]["paths"]["data"] = None
    path.write_text(yaml.safe_dump(d))
    wd = h.build(h.write_job({"staging.need_mb": 1, "staging.archive_to": "none"}))
    in_job(monkeypatch, tmp_path, 8)
    assert run(wd) == 0
    results = tmp_path / "data" / wd.relative_to((tmp_path / "home").resolve())
    assert (results / "state.json").is_file() == (chosen == "data")
    assert (results if chosen == "data" else wd).joinpath(".mdjobs-owner.json").is_file() == (chosen == "data")


def test_space_test_fails_before_anything_runs(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the results folder should be")
    wd = h.build(h.write_job({"staging.need_mb": 1, "staging.results_to": str(blocked)}))
    in_job(monkeypatch, tmp_path, 10)
    h.clear_mock_log()
    with pytest.raises(Exception, match="cannot write 1 MB"):
        run(wd)
    assert h.mock_calls() == []


def test_sigusr1_copies_the_results_while_the_job_runs(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1, "staging.sync_every_s": 100000}))
    in_job(monkeypatch, tmp_path, 11)
    seen = {}

    def after(i, stage):
        if i == 0:
            assert not (wd / "min.out").exists()
            signal.raise_signal(signal.SIGUSR1)
            seen["copied"] = (wd / "min.out").exists() and (wd / "11" / "min.out").exists()

    assert execute(wd, hooks=Hooks(after_stage=after)) == 0
    assert seen == {"copied": True}


def test_a_file_the_run_removes_does_not_come_back(tmp_path, monkeypatch, slurm):
    """OPES extension: the finished prod.gro and .prod_done are removed in scratch; a wall-time stop later in the same job
    must not leave them in the results folder for the next job to restore."""
    h = staged_harness(tmp_path, monkeypatch, "opes")
    wd = h.build(h.write_job({"staging.need_mb": 1}, tag="x"))
    in_job(monkeypatch, tmp_path, 20)
    assert run(wd) == 0 and (wd / "prod.gro").exists()
    h.build(h.write_job({"staging.need_mb": 1, "prod.ns": 0.016}, tag="x"))
    monkeypatch.setenv("MOCK_WALLTIME_UNITS", "100")
    in_job(monkeypatch, tmp_path, 21)
    assert run(wd) == 4
    assert not (wd / "prod.gro").exists() and not (wd / ".prod_done").exists()
    assert (wd / ".replaced" / "staging-21" / "prod.gro").exists()  # kept, not deleted
    monkeypatch.delenv("MOCK_WALLTIME_UNITS")
    in_job(monkeypatch, tmp_path, 22)
    assert run(wd) == 0
    assert json.loads((wd / "prod.tpr").read_text())["nsteps"] == 4000 and (wd / ".prod_done").exists()
    assert registry.get("opes").progress(wd).finished


def test_without_slurm_the_job_runs_in_place(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job())
    monkeypatch.delenv("SLURM_JOB_ID", raising=False)
    assert run(wd) == 0 and (wd / "min.out").is_file()


def test_a_killed_job_leaves_its_results_for_the_next_one(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1}))
    in_job(monkeypatch, tmp_path, 30)

    def stop(i, stage):
        if i == 1:
            raise SimulatedKill()

    with pytest.raises(SimulatedKill):
        run(wd, hooks=Hooks(after_stage=stop))
    h.clear_mock_log()
    in_job(monkeypatch, tmp_path, 31)
    assert run(wd) == 0
    assert "min" not in h.mock_calls() and (wd / "state.json").exists()


# ------------------------------------------------------------------------------------------ foreign results, failures
def test_results_of_another_identity_are_not_continued(tmp_path, monkeypatch, slurm):
    h = staged_harness(tmp_path, monkeypatch)
    spec = {"staging.need_mb": 1, "staging.results_to": "data"}
    wd = h.build(h.write_job(spec, tag="own"))
    in_job(monkeypatch, tmp_path, 40)
    assert run(wd) == 0
    h.build(h.write_job(spec | {"toy.seed_label": "other"}, tag="own"), force=True)  # the old run leaves the job dir
    in_job(monkeypatch, tmp_path, 41)
    h.clear_mock_log()
    with pytest.raises(ConfigError, match="must not continue"):
        run(wd)
    assert h.mock_calls() == [] and json.loads((wd / "state.json").read_text())["status"] == "failed"


def test_results_folders_are_not_shared_or_adopted_silently(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    shared = tmp_path / "shared"
    spec = {"staging.need_mb": 1, "staging.results_to": str(shared), "staging.archive_to": "none"}
    first = h.build(h.write_job(spec, tag="one"))
    second = h.build(h.write_job(spec, tag="two"))
    in_job(monkeypatch, tmp_path, 50)
    assert run(first) == 0
    in_job(monkeypatch, tmp_path, 51)
    with pytest.raises(ConfigError, match="belong to the job directory"):
        run(second)
    (shared / ".mdjobs-owner.json").unlink()  # result files that nothing records
    in_job(monkeypatch, tmp_path, 52)
    with pytest.raises(ConfigError, match="nothing records"):
        run(first)
    assert run(first, allow_config_change=True) == 0


def test_a_failed_copy_back_fails_the_job_and_stops_the_next_one(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1}, tag="cf"))
    in_job(monkeypatch, tmp_path, 60)
    real = staging._copy

    def quota(source, target):
        if target.name.startswith("prod") and wd in target.parents:
            raise OSError(122, "Disk quota exceeded")
        real(source, target)

    monkeypatch.setattr(staging, "_copy", quota)
    assert run(wd) == 1
    assert (wd / ".mdjobs-copy-failed").is_file() and (wd / "min.out").is_file()
    monkeypatch.setattr(staging, "_copy", real)
    in_job(monkeypatch, tmp_path, 61)
    with pytest.raises(MdjobsError, match="could not copy its results back"):
        run(wd)


def test_done_markers_are_not_copied_after_a_failure(tmp_path, monkeypatch):
    assert staging._is_marker("07_Prod_001.done") and staging._is_marker(".prod_done") and staging._is_marker("em1.gro")
    assert not staging._is_marker("prod.cpt")


def test_sigusr1_before_the_run_does_not_kill_the_job(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1}, tag="u"))
    in_job(monkeypatch, tmp_path, 70)
    real = staging.Staging.space_test

    def warned(self):
        signal.raise_signal(signal.SIGUSR1)
        real(self)

    monkeypatch.setattr(staging.Staging, "space_test", warned)
    assert execute(wd) == 0


def test_the_job_id_is_recorded_before_anything_runs(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1}, tag="id"))
    in_job(monkeypatch, tmp_path, 80)
    seen = []

    def after(i, stage):
        if i == 0:
            seen.append(json.loads((wd / "state.json").read_text()))

    assert run(wd, hooks=Hooks(after_stage=after)) == 0
    assert seen[0]["slurm_ids"] == ["80"] and seen[0]["job_id"] == "80" and seen[0]["status"] == "running"


def test_status_shows_the_progress_of_a_job_whose_results_are_elsewhere(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch, "opes")
    wd = h.build(h.write_job({"staging.need_mb": 1, "staging.results_to": "data"}, tag="sd"))
    in_job(monkeypatch, tmp_path, 90)
    assert run(wd) == 0
    row = describe(wd)
    assert row["stage"] == "finished" and row["progress"].endswith("ns") and not (wd / "prod.gro").exists()


def test_a_retired_file_never_overwrites_an_earlier_one(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1}, tag="re"))
    in_job(monkeypatch, tmp_path, 95)
    s = staging.Staging(jobdir.load_resolved(wd))
    for text in ("one", "two"):
        (wd / "x.out").write_text(text)
        s._retire("x.out")
    kept = wd / ".replaced" / "staging-95"
    assert (kept / "x.out").read_text() == "one" and (kept / "x.out.1").read_text() == "two"


def test_a_directory_whose_results_are_elsewhere_is_not_started_again(tmp_path, monkeypatch, slurm):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1, "staging.archive_to": "none"}))
    in_job(monkeypatch, tmp_path, 8)
    assert run(wd) == 0  # results stay in the job directory
    path = tmp_path / "machines.yaml"
    d = yaml.safe_load(path.read_text())
    del d["testbox"]["staging"]  # the default is now the data area
    path.write_text(yaml.safe_dump(d))
    h.build(h.tmp / "j1" / h.example)
    h.clear_mock_log()
    in_job(monkeypatch, tmp_path, 9)
    with pytest.raises(ConfigError, match="results_to: home"):
        run(wd)
    assert h.mock_calls() == []
    in_job(monkeypatch, tmp_path, 10)
    assert run(wd, allow_config_change=True) == 0  # the new, empty folder: the job starts over there
    results = tmp_path / "data" / wd.relative_to((tmp_path / "home").resolve())
    assert "min" in h.mock_calls() and json.loads((wd / "state.json").read_text())["results_dir"] == str(results)


def test_a_run_in_place_does_not_repeat_results_that_are_elsewhere(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1, "staging.results_to": "data", "staging.archive_to": "none"}))
    in_job(monkeypatch, tmp_path, 8)
    assert run(wd) == 0
    before = (wd / "state.json").read_text()
    monkeypatch.delenv("SLURM_JOB_ID")  # `mdjobs run` by hand
    h.clear_mock_log()
    with pytest.raises(ConfigError, match="not staged"):
        run(wd)
    assert h.mock_calls() == [] and (wd / "state.json").read_text() == before
    assert run(wd, allow_config_change=True) == 0 and "min" in h.mock_calls()
    assert "results_dir" not in json.loads((wd / "state.json").read_text())
    h.clear_mock_log()
    assert run(wd) == 0 and h.mock_calls() == []  # asked once only


def test_data_folders_of_jobs_outside_home_do_not_collide(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1}))
    in_job(monkeypatch, tmp_path, 8)
    rj = jobdir.load_resolved(wd)
    job = staging.Staging(rj)
    data = tmp_path / "data"
    outside = (tmp_path / "elsewhere" / "md" / "rep1").resolve()
    job.workdir = outside
    assert job._folder("data", "results_to") == data / "_outside_home" / Path(*outside.parts[1:])
    job.workdir = (tmp_path / "home").resolve() / Path(*outside.parts[1:])  # the same path, but under home
    assert job._folder("data", "results_to") == data / Path(*outside.parts[1:])
    job.workdir = (data / "md" / "rep1").resolve()
    assert job._folder("data", "results_to") == job.workdir  # already in the data area


def test_external_inputs_are_copied_to_scratch_and_handed_to_the_stages(tmp_path, monkeypatch):
    h = staged_harness(tmp_path, monkeypatch)
    wd = h.build(h.write_job({"staging.need_mb": 1}))
    outside = tmp_path / "elsewhere" / "extra.dat"
    outside.parent.mkdir()
    outside.write_text("data\n")
    monkeypatch.setattr(type(h.plugin), "external_inputs", lambda self, job: [outside, outside.parent / "missing"])
    scratch = in_job(monkeypatch, tmp_path, 20)
    seen = []
    original = staging.Runner.run

    def spy(runner):
        code = original(runner)
        seen.append(runner.ctx.local(outside))
        return code

    monkeypatch.setattr(staging.Runner, "run", spy)
    assert run(wd) == 0
    copy = scratch / staging.INPUT_COPIES / "1" / outside.name
    assert seen == [copy] and copy.read_text() == "data\n"
    assert not (wd / staging.INPUT_COPIES).exists()  # never copied back as a result


@pytest.mark.parametrize("method", ["cmd", "gamd"])
def test_a_staged_amber_run_reads_its_topology_and_coordinates_from_scratch(tmp_path, monkeypatch, method):
    h = staged_harness(tmp_path, monkeypatch, method)
    wd = h.build(h.write_job({"staging.need_mb": 1}))
    rj = jobdir.load_resolved(wd)
    originals = rj.plugin.external_inputs(rj.job)
    assert rj.job.system.prmtop in originals and rj.job.system.inpcrd in originals
    scratch = in_job(monkeypatch, tmp_path, 21)
    assert run(wd) == 0
    commands = (scratch / "commands.log").read_text()
    for n, source in enumerate(originals, 1):
        copy = scratch / staging.INPUT_COPIES / str(n) / source.name
        assert copy.read_bytes() == source.read_bytes()
        assert str(copy) in commands and str(source) not in commands
    assert not (wd / staging.INPUT_COPIES).exists()  # never copied back as a result
