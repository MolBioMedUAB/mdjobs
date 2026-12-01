"""08_Long (M7): the templates, parity of the 08 segments with md_pipeline/run_MD.sh, and the scenarios."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import REPO, Harness

from mdjobs.core import jobdir, registry
from mdjobs.core.errors import ConfigError

MOCK = REPO / "tests" / "mocks" / "mock_pmemd.py"
LEGACY = REPO / "md_pipeline"


@pytest.fixture
def h(tmp_path, monkeypatch):
    monkeypatch.delenv("MOCK_RELAX_NS", raising=False)
    return Harness(tmp_path, registry.get("cmd"), monkeypatch)


def argv_of(h: Harness) -> dict[str, list[str]]:
    calls = [json.loads(x) for x in h.mock_log.read_text().splitlines()]
    return {c["label"]: c["argv"] for c in calls}


def flag(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


def test_the_solution_template_is_the_legacy_input(h):
    wd = h.build(h.write_job({"md.barostat": "mc", "md.traj_ps": 100, "long.ns": 500}))
    assert (wd / "inputs" / "08_Long.in").read_text() == (LEGACY / "08_Long.in").read_text()


def test_the_membrane_input_keeps_surface_tension_and_4fs(h):
    h.example = "cmd_membrane.yaml"
    p = h.write_job()
    assert "long-membrane-unvalidated" in [i.code for i in jobdir.core_issues(h.load(p))]
    text = (h.build(p) / "inputs" / "08_Long.in").read_text()
    for expected in (
        "dt=0.004",
        "gamma_ln=2.0",
        "ntp=3, csurften=3, gamma_ten=0.0, ninterface=2, barostat=1,",
        "UNVALIDATED",
    ):
        assert expected in text, expected
    assert "ntwx=25000," in text and "ntpr=2500, ntwr=250000" in text


def test_long_runs_after_the_gate_with_the_hmr_topology(h):
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    assert h.mock_calls()[-2:] == ["08_Long_001", "08_Long_002"]
    argv = argv_of(h)
    first, second = argv["08_Long_001"], argv["08_Long_002"]
    assert flag(first, "-p").endswith("example_hmr.parm7") and flag(argv["07_Prod_001"], "-p").endswith("example.parm7")
    assert flag(first, "-c") == "07_Prod_002.rst7" and flag(second, "-c") == "08_Long_001.rst7" and "-ref" not in first
    mdin = (wd / "08_Long_001.mdin").read_text()
    assert "nstlim=500000," in mdin  # 2 ns at 4 fs
    assert (wd / "08_Long.hmr.sha256").is_file()
    progress = registry.get("cmd").progress(wd)
    assert progress.finished and (progress.done, progress.total) == (8, 8)


def test_gate_failure_does_not_start_long(h, monkeypatch):
    monkeypatch.setenv("MOCK_RELAX_NS", "80")
    wd = h.build(h.write_job({"md.prod_ns": 100, "md.seg_ns": 25, "gate.window_ns": 50}))
    assert h.run(wd) == 3
    assert not any(c.startswith("08_") for c in h.mock_calls())


def test_long_can_be_switched_off(h):
    wd = h.build(h.write_job({"long.enabled": False}))
    assert not (wd / "inputs" / "08_Long.in").exists()
    assert h.run(wd) == 0 and h.mock_calls()[-1] == "07_Prod_002"


def test_a_longer_long_ns_adds_segments(h):
    wd = h.build(h.write_job(tag="x"))
    assert h.run(wd) == 0
    h.build(h.write_job({"long.ns": 8}, tag="x"))
    h.clear_mock_log()
    assert h.run(wd) == 0 and h.mock_calls() == ["08_Long_003", "08_Long_004"]


def test_the_hmr_topology_cannot_change_once_long_started(h):
    p = h.write_job(tag="hm")
    wd = h.build(p)
    assert h.run(wd) == 0
    hmr = p.parent / "example_hmr.parm7"
    hmr.write_text(hmr.read_text() + "\n")  # another file with the same atoms
    longer = h.write_job({"long.ns": 8}, tag="hm")
    hmr.write_text(hmr.read_text() + "\n")
    assert "hmr-changed" in [i.code for i in jobdir.core_issues(h.load(longer))]
    assert h.run(wd) == 0  # nothing left to run: the finished segments are not questioned
    jobdir_yaml = jobdir.load_resolved(wd)
    assert jobdir_yaml.job.long.ns == 4
    (wd / "08_Long_002.done").unlink()
    assert h.run(wd) == 2


def test_smoke_runs_one_long_segment(h):
    wd = h.build(h.write_job())
    assert h.run(wd, smoke=True) == 0
    mdin = (wd / "dryrun" / "08_Long_001.mdin").read_text()
    assert "nstlim=20," in mdin and not (wd / "dryrun" / "08_Long_002.done").exists()


def test_validate_asks_for_a_matching_hmr_topology(h):
    def codes(mutations):
        return [i.code for i in jobdir.core_issues(h.load(h.write_job(mutations))) if i.severity == "error"]

    assert codes({"long.prmtop_hmr": None}) == ["long-hmr-missing"]
    assert codes({"long.prmtop_hmr": "nothing.parm7"}) == ["file-missing"]
    p = h.write_job(tag="mm")
    other = p.parent / "example_hmr.parm7"
    other.write_text(other.read_text().replace("ALA GLY", "GLY ALA"))
    assert "hmr-mismatch" in [i.code for i in jobdir.core_issues(h.load(p))]
    with pytest.raises(ConfigError, match="whole|int"):
        h.load(h.write_job({"long.ns": 2.5}))


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash to run the legacy driver")
def test_long_segments_match_the_md_pipeline_driver(tmp_path, monkeypatch):
    (tmp_path / "port").mkdir()
    h = Harness(tmp_path / "port", registry.get("cmd"), monkeypatch)
    job = h.write_job({"md.barostat": "mc", "sanity.watch_s": 3600}, tag="job")
    legacy = tmp_path / "legacy_run"
    shutil.copytree(LEGACY, legacy, ignore=shutil.ignore_patterns("analysis", "mdinfo", "sander.stdout", "test_min.*"))
    for source, target in (("example.parm7", "alox5_sol.parm7"), ("example_hmr.parm7", "alox5_sol_hmr.parm7")):
        shutil.copy(job.parent / source, legacy / target)
    shutil.copy(job.parent / "example.rst7", legacy / "alox5_sol.rst7")
    log = tmp_path / "legacy_calls.log"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "MDJOBS_PHASE": "run",
        "PMEMD_CPU": f"{sys.executable} {MOCK} --device cpu",
        "PMEMD_GPU": f"{sys.executable} {MOCK} --device gpu",
        "CPPTRAJ": "/nonexistent",
        "MOCK_LOG": str(log),
        "PROD_NS": "4",
        "SEG_NS": "2",
        "LONG_NS": "4",
        "DENS_CHUNKS": "2",
    }
    done = subprocess.run(["bash", "run_MD.sh"], cwd=legacy, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    h.clear_mock_log()
    wd = h.build(job)
    assert h.run(wd) == 0

    def long_calls(path: Path) -> list[list[str]]:
        out = []
        for line in path.read_text().splitlines():
            c = json.loads(line)
            if c["label"].startswith("08_Long"):
                argv = [Path(x).name if x.startswith("/") else x for x in c["argv"]]
                argv[argv.index("-p") + 1] = "<hmr>"
                out.append(argv)
        return out

    assert long_calls(log) == long_calls(h.mock_log) and len(long_calls(log)) == 2
    for name in ("08_Long_001.mdin", "08_Long_002.mdin"):
        port, old = (wd / name).read_text().split("\n", 1), (legacy / name).read_text().split("\n", 1)
        assert port[1] == old[1], name
        assert old[0].replace("500 ns", "4 ns") == port[0]  # the legacy title names 500 ns whatever LONG_NS is


def test_07_cannot_be_extended_once_long_started(h):
    p = h.write_job(tag="pl")
    wd = h.build(p)
    assert h.run(wd) == 0
    longer = h.write_job({"md.prod_ns": 8}, tag="pl")
    assert "prod-after-long" in [i.code for i in jobdir.core_issues(h.load(longer))]
    (wd / "07_Prod_002.done").unlink()  # as if a new 07 segment were asked for
    h.clear_mock_log()
    assert h.run(wd) == 2 and h.mock_calls() == []


def test_a_wrong_hmr_topology_can_be_replaced_until_a_segment_finishes(h, monkeypatch):
    p = h.write_job(tag="fx")
    wd = h.build(p)
    monkeypatch.setenv("MOCK_FAIL_STAGE", "08_Long_001")
    assert h.run(wd) == 1 and (wd / "08_Long.hmr.sha256").is_file()
    monkeypatch.delenv("MOCK_FAIL_STAGE")
    hmr = p.parent / "example_hmr.parm7"
    hmr.write_text(hmr.read_text() + "\n")
    assert "hmr-changed" not in [i.code for i in jobdir.core_issues(h.load(p))]
    assert h.run(wd) == 0 and (wd / "08_Long_002.done").exists()


def test_an_unrepartitioned_topology_is_warned_about(h):
    p = h.write_job(tag="mass")
    hmr = p.parent / "example_hmr.parm7"
    hmr.write_text(hmr.read_text() + "%FLAG MASS\n%FORMAT(5E16.8)\n  1.20100000E+01  1.00800000E+00\n")
    assert "hmr-not-repartitioned" in [i.code for i in jobdir.core_issues(h.load(p))]
    hmr.write_text(hmr.read_text() + "  3.02400000E+00\n")
    assert "hmr-not-repartitioned" not in [i.code for i in jobdir.core_issues(h.load(p))]


def test_force_over_another_identity_ignores_the_old_long_stage(h):
    wd = h.build(h.write_job(tag="fo"))
    assert h.run(wd) == 0
    h.build(h.write_job({"md.temp_k": 300.0, "md.prod_ns": 8}, tag="fo"), force=True)
    assert (wd / ".replaced" / "run-1" / "08_Long_001.done").is_file()
