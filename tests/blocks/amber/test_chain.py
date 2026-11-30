"""The Amber blocks through the real runner with the mock engines: the scenarios of gamd_pipeline/tests/run_tests.sh (A-L)
that exist at block level, plus box restarts, sanity failures, seeds, engine arguments and resume."""

import json
import os
import re
import shutil
import time
from pathlib import Path

import pytest
import yaml
from helpers import SimulatedKill, write_machines

from mdjobs.core import jobdir, registry
from mdjobs.core.config import load_job
from mdjobs.core.runner import Hooks, Runner

HERE = Path(__file__).parent
FIX = HERE.parents[1] / "fixtures" / "legacy"
MOCK = "{python} {repo}/tests/mocks/mock_pmemd.py"
KNOBS = (
    "MOCK_FAIL_STAGE",
    "MOCK_BLOWUP_STAGE",
    "MOCK_SLOW_BLOWUP_STAGE",
    "MOCK_SLOW_SECONDS",
    "MOCK_BOX_STAGE",
    "MOCK_BOX_TIMES",
    "MOCK_NAN_STAGE",
    "MOCK_NO_RESTART_STAGE",
    "MOCK_LOW_DENSITY_STAGE",
    "MOCK_RELAX_NS",
    "MOCK_NO_GAMD_RESTART",
    "MOCK_REWRITE_GAMD_RESTART",
    "MOCK_CPPTRAJ_FAIL",
)


class Amber:
    def __init__(self, tmp: Path, monkeypatch):
        self.tmp = tmp
        registry.discover(extra=[HERE / "methods"])
        machines = write_machines(tmp)
        d = yaml.safe_load(machines.read_text())
        d["testbox"]["engines"] = {
            "amber": {"pmemd_cpu": f"{MOCK} --device cpu", "pmemd_gpu": f"{MOCK} --device gpu"},
            "cpptraj": {"path": "{python} {repo}/tests/mocks/mock_cpptraj.py"},
        }
        machines.write_text(yaml.safe_dump(d))
        self.machines = machines
        monkeypatch.setenv("MDJOBS_MACHINES", str(machines))
        monkeypatch.setenv("MDJOBS_MACHINE", "testbox")
        self.mock_log = tmp / "mock.log"
        monkeypatch.setenv("MOCK_LOG", str(self.mock_log))
        shutil.copyfile(FIX / "mini.parm7", tmp / "model.parm7")
        (tmp / "model.rst7").write_text("mock t=0\nmodel coordinates\n")
        self.n = 0

    def job(self, system="solution", name=None, **blocks) -> Path:
        """A job YAML; keyword arguments update a block (a value of None removes it, e.g. gamd=None)."""
        self.n += 1
        name = name or f"j{self.n}"
        raw = {
            "schema": 1,
            "name": name,
            "method": "ambertest",
            "workdir": str(self.tmp / "work" / name),
            "system": {
                "type": system,
                "prmtop": "model.parm7",
                "inpcrd": "model.rst7",
                "protein_residues": "1-6",
                "het_residues": "7-8",
            },
            "md": {"prod_ns": 50, "seg_ns": 25},
            "gate": {"window_ns": 50},
            "gamd": {"prod_ns": 50},
        }
        for key, value in blocks.items():
            raw[key] = None if value is None else {**raw.get(key, {}), **value}
        path = self.tmp / f"{name}.yaml"
        path.write_text(yaml.safe_dump(raw, sort_keys=False))
        return path

    def build(self, path: Path) -> Path:
        loaded = load_job(path)
        issues = jobdir.core_issues(loaded)
        assert not jobdir.has_errors(issues), [str(i) for i in issues]
        jobdir.build_job(loaded)
        return loaded.job.workdir

    def run(self, wd: Path, **kw) -> int:
        return Runner(wd, install_signals=False, **kw).run()

    def calls(self) -> list[dict]:
        if not self.mock_log.exists():
            return []
        return [json.loads(line) for line in self.mock_log.read_text().splitlines()]

    def by_label(self) -> dict[str, dict]:
        return {c["label"]: c for c in self.calls()}

    def labels(self) -> list[str]:
        return [c["label"] for c in self.calls()]


@pytest.fixture
def a(tmp_path, monkeypatch, registry_state):
    for knob in KNOBS:
        monkeypatch.delenv(knob, raising=False)
    return Amber(tmp_path, monkeypatch)


def arg(call, flag):
    argv = call["argv"]
    return argv[argv.index(flag) + 1] if flag in argv else None


def ig(wd, name):
    m = re.search(r"ig=(-?\d+)", (wd / f"{name}.mdin").read_text())
    return int(m.group(1)) if m else None


SETUP = ["01_Min", "02_Min2", "03_Heat", *[f"04_Density_00{i}" for i in range(1, 6)], "05_Back", "06_Calpha"]
FULL = SETUP + ["07_Prod_001", "07_Prod_002", "09_GaMD_Equil", "10_GaMD_Prod_001", "10_GaMD_Prod_002"]


# ------------------------------------------------------------------------------------------ A, B: full flow
def test_A_solution_full_flow(a):
    wd = a.build(a.job())
    assert a.run(wd) == 0
    assert a.labels() == FULL
    for name in FULL:
        for suffix in ("done", "mdin", "out", "rst7", "log"):
            assert (wd / f"{name}.{suffix}").exists(), f"{name}.{suffix}"
        assert (wd / "coords" / f"{name}.rst7").exists() and (wd / "coords" / f"{name}.pdb").exists()
        assert not (wd / "coords" / f"{name}.cpptraj.log").exists()
    assert (wd / "07_Prod.equil_check.txt").read_text().strip().endswith("(system-level observables only)")
    assert (wd / "09_GaMD_Equil.gamd.log").exists() and (wd / "10_GaMD_Prod_002.gamd.log").exists()
    assert not (wd / "gamd.log").exists()
    assert (wd / "09_GaMD_Equil.gamd-restart.dat").read_text() == (wd / "gamd-restart.dat").read_text()


def test_engine_arguments_and_chaining_of_restarts(a):
    wd = a.build(a.job())
    assert a.run(wd) == 0
    calls = a.by_label()
    assert arg(calls["01_Min"], "--device") == "cpu"
    assert {arg(c, "--device") for n, c in calls.items() if n != "01_Min"} == {"gpu"}
    for name, call in calls.items():
        mdin = (wd / f"{name}.mdin").read_text()
        assert ("-ref" in call["argv"]) == ("ntr=1" in mdin), name
        assert ("-x" in call["argv"]) == ("imin=0" in mdin), name
        if "-ref" in call["argv"]:
            assert arg(call, "-ref") == arg(call, "-c"), "restraint reference = the stage's own start coordinates"
        assert arg(call, "-p").endswith("model.parm7") and arg(call, "-inf") == f"{name}.mdinfo"
    assert arg(calls["01_Min"], "-c").endswith("model.rst7")
    previous = dict(zip(FULL[1:], FULL, strict=False))
    for name in FULL[1:]:
        if name in ("09_GaMD_Equil", "10_GaMD_Prod_001"):
            continue
        assert arg(calls[name], "-c") == f"{previous[name]}.rst7", name
    assert arg(calls["09_GaMD_Equil"], "-c") == "07_Prod_002.rst7"
    assert arg(calls["10_GaMD_Prod_001"], "-c") == "09_GaMD_Equil.rst7"


def test_seeds_and_segment_lengths(a):
    wd = a.build(a.job())
    assert a.run(wd) == 0
    # ig = replica*100000 + offset + ordinal (GaMD offset 9000)
    assert [ig(wd, n) for n in ("03_Heat", "04_Density_001", "04_Density_005", "05_Back", "06_Calpha")] == [
        100003,
        100004,
        100008,
        100009,
        100010,
    ]
    assert [ig(wd, n) for n in ("07_Prod_001", "07_Prod_002")] == [100011, 100012]
    assert [ig(wd, n) for n in ("09_GaMD_Equil", "10_GaMD_Prod_001", "10_GaMD_Prod_002")] == [109013, 109014, 109015]
    assert "nstlim=12500000" in (wd / "07_Prod_001.mdin").read_text()
    # GaMD production: 50 ns = 25,000,000 steps, 12,500,000 per segment (ntave 10000)
    assert "nstlim=12500000" in (wd / "10_GaMD_Prod_002.mdin").read_text()


def test_B_membrane_full_flow(a):
    wd = a.build(a.job("membrane"))
    assert a.run(wd) == 0
    assert a.labels()[:7] == ["01_Min", "02_Min2", "03_Heat", "04_Heat2", "05_Back", "06_Calpha", "07_Prod_001"]
    assert ig(wd, "07_Prod_001") == 100007


def test_a_short_last_gamd_segment(a):
    wd = a.build(a.job(gamd={"prod_ns": 30}))  # 15,000,000 steps = 12,500,000 + 2,500,000
    assert a.run(wd) == 0
    assert "nstlim=2500000" in (wd / "10_GaMD_Prod_002.mdin").read_text()
    state = json.loads((wd / "state.json").read_text())
    assert state["stages"]["10_GaMD_Prod_002"]["length"] == 2500000


def test_replica_changes_every_seed(a):
    path = a.job()
    raw = yaml.safe_load(path.read_text())
    raw["replica"] = 3
    path.write_text(yaml.safe_dump(raw))
    wd = a.build(path)
    assert a.run(wd) == 0
    assert ig(wd, "03_Heat") == 300003 and ig(wd, "09_GaMD_Equil") == 309013


def test_cpu_stages_forces_the_cpu_engine(a):
    wd = a.build(a.job(md={"cpu_stages": ["04_Density"]}, gamd=None))
    assert a.run(wd) == 0
    devices = {name: arg(c, "--device") for name, c in a.by_label().items()}
    assert devices["04_Density_003"] == "cpu" and devices["05_Back"] == "gpu"


# ------------------------------------------------------------------------------------------ C, D: gate
def test_C_gate_failure_exits_3_and_gamd_does_not_start(a, monkeypatch):
    monkeypatch.setenv("MOCK_RELAX_NS", "80")
    wd = a.build(a.job(md={"prod_ns": 100}))
    assert a.run(wd) == 3
    assert "RESULT: FAIL" in (wd / "07_Prod.equil_check.txt").read_text()
    assert not list(wd.glob("09_*.mdin")) and not (wd / "09_GaMD_Equil.done").exists()
    before = len(a.calls())
    assert a.run(wd) == 3 and len(a.calls()) == before, "a chained job exits 3 at once"


def test_D_gate_extension_until_it_passes(a, monkeypatch):
    monkeypatch.setenv("MOCK_RELAX_NS", "80")
    wd = a.build(a.job(md={"prod_ns": 100}, gate={"window_ns": 50, "extend_ns": 100}, gamd={"prod_ns": 25}))
    assert a.run(wd) == 0
    segments = sorted(p.name for p in wd.glob("07_Prod_*.done"))
    n = len(segments)
    assert n > 4, segments
    assert ig(wd, f"07_Prod_{n:03d}") == 100010 + n
    assert ig(wd, "09_GaMD_Equil") == 109000 + 10 + n + 1, "GaMD seeds follow the number of 07 segments"
    assert arg(a.by_label()["09_GaMD_Equil"], "-c") == f"07_Prod_{n:03d}.rst7"
    assert a.run(wd) == 0 and len(a.labels()) == len(set(a.labels())), "nothing is run twice"


def test_the_gate_ignores_an_unfinished_segment(a):
    """A segment cut off by a kill leaves a partial .out without .done: the gate must not read it (DEVIATIONS 32)."""
    reference = a.build(a.job(name="ref", gamd=None))
    assert a.run(reference) == 0
    wd = a.build(a.job(name="cut", gamd=None))

    def kill(i, stage):
        if stage.name == "07_Prod":
            raise SimulatedKill()

    with pytest.raises(SimulatedKill):
        a.run(wd, hooks=Hooks(after_stage=kill))
    partial = "".join(
        f" NSTEP = {k}   TIME(PS) = {50000 + k * 600:.3f}  TEMP(K) = 400.00  PRESS = 0.0\n EPtot = {-100000 - k * 5000}.0\n"
        " VOLUME = 999999.0\n Density = 1.0000\n"
        for k in range(1, 40)
    )
    (wd / "07_Prod_003.out").write_text(partial)
    assert a.run(wd) == 0, "the partial segment would make the gate fail"
    assert (wd / "07_Prod.equil_check.txt").read_text() == (reference / "07_Prod.equil_check.txt").read_text()


def test_gate_not_evaluable_exits_3(a):
    wd = a.build(a.job(gate={"window_ns": 75}))
    assert a.run(wd) == 3
    assert not (wd / "07_Prod.equil_check.txt").exists()


def test_gate_disabled(a, monkeypatch):
    monkeypatch.setenv("MOCK_RELAX_NS", "80")
    assert a.run(a.build(a.job(gate={"enabled": False}))) == 0


# ------------------------------------------------------------------------------------------ E, resume
def test_E_rerun_skips_everything(a):
    wd = a.build(a.job())
    assert a.run(wd) == 0
    before = len(a.calls())
    assert a.run(wd) == 0 and len(a.calls()) == before


@pytest.mark.parametrize("stop_after", [0, 3, 6, 7, 8])  # 01, chunks, 07, gate, GaMD equilibration
def test_resume_gives_the_same_restarts_as_an_uninterrupted_run(a, stop_after):
    reference = a.build(a.job(name="ref"))
    assert a.run(reference) == 0
    wd = a.build(a.job(name="cut"))

    def kill(i, stage):
        if i == stop_after:
            raise SimulatedKill()

    with pytest.raises(SimulatedKill):
        a.run(wd, hooks=Hooks(after_stage=kill))
    assert a.run(wd) == 0
    names = sorted(p.name for p in reference.glob("*.rst7"))
    assert names == sorted(p.name for p in wd.glob("*.rst7"))
    for name in names:
        assert (wd / name).read_text() == (reference / name).read_text(), name


# ------------------------------------------------------------------------------------------ G: smoke
@pytest.mark.parametrize("system", ["solution", "membrane"])
def test_G_smoke_run_is_tiny_and_separate(a, system):
    wd = a.build(a.job(system))
    assert a.run(wd, smoke=True) == 0
    dry = wd / "dryrun"
    assert not list(wd.glob("*.done"))
    assert (dry / "07_Prod_001.done").exists() and not (dry / "07_Prod_002.done").exists()
    if system == "solution":
        assert (dry / "04_Density_001.done").exists() and not (dry / "04_Density_002.done").exists()
    mdin = (dry / "01_Min.mdin").read_text()
    assert "maxcyc=20" in mdin and "ncyc=10" in mdin and "ntpr=10" in mdin
    assert "nstlim=20" in (dry / "07_Prod_001.mdin").read_text()
    equil = (dry / "09_GaMD_Equil.mdin").read_text()
    assert "nstlim=80" in equil and "ntave=20" in equil and "ntcmd=40" in equil
    assert "nstlim=40" in (dry / "10_GaMD_Prod_001.mdin").read_text()


# ------------------------------------------------------------------------------------------ I, J, L: failures
def test_I_engine_failure_is_reported(a, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_FAIL_STAGE", "05_Back")
    wd = a.build(a.job())
    assert a.run(wd) == 1
    err = capsys.readouterr().err
    assert "05_Back: engine exited with status 1" in err and "mock failure" in err
    assert (wd / "04_Density_005.done").exists() and not (wd / "05_Back.done").exists()


def test_J_blow_up_in_the_gamd_equilibration_is_caught(a, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_BLOWUP_STAGE", "09_GaMD")
    wd = a.build(a.job(sanity={"watch_s": 3600}))
    assert a.run(wd) == 1
    assert "overflowed fields (****)" in capsys.readouterr().err
    assert (wd / "09_GaMD_Equil.rst7.FAILED").exists() and not (wd / "09_GaMD_Equil.done").exists()


def test_L_watchdog_stops_a_running_engine(a, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_SLOW_BLOWUP_STAGE", "07_Prod_002")
    monkeypatch.setenv("MOCK_SLOW_SECONDS", "60")
    wd = a.build(a.job(sanity={"watch_s": 0.2}))
    start = time.time()
    assert a.run(wd) == 1
    assert time.time() - start < 45, "the engine would have stayed alive for 60 s"
    assert "[watch] 07_Prod_002" in capsys.readouterr().out
    assert not (wd / "07_Prod_002.done").exists()


def test_low_density_fails_only_where_the_density_is_checked(a, monkeypatch):
    monkeypatch.setenv("MOCK_LOW_DENSITY_STAGE", "05_Back")
    assert a.run(a.build(a.job(gamd=None))) == 0
    monkeypatch.setenv("MOCK_LOW_DENSITY_STAGE", "07_Prod_001")
    wd = a.build(a.job(gamd=None))
    assert a.run(wd) == 1 and (wd / "07_Prod_001.rst7.FAILED").exists()


def test_sanity_disabled_lets_a_blow_up_pass(a, monkeypatch):
    monkeypatch.setenv("MOCK_BLOWUP_STAGE", "07_Prod_001")
    assert a.run(a.build(a.job(gamd=None, sanity={"enabled": False}, gate={"enabled": False}))) == 0


def test_nan_fails_the_stage(a, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_NAN_STAGE", "03_Heat")
    assert a.run(a.build(a.job())) == 1
    assert "numerical problem in 03_Heat.out" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------ box restarts
def test_box_restart_reruns_the_stage_from_the_last_restart(a, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_BOX_STAGE", "05_Back")
    monkeypatch.setenv("MOCK_BOX_TIMES", "2")
    wd = a.build(a.job(gamd=None))
    assert a.run(wd) == 0
    calls = [c for c in a.calls() if c["label"] == "05_Back"]
    starts = ["04_Density_005.rst7", "05_Back.boxrestart1.rst7", "05_Back.boxrestart2.rst7"]
    assert [arg(c, "-c") for c in calls] == starts
    assert [arg(c, "-ref") for c in calls] == starts
    assert (wd / "05_Back.boxrestart2.rst7").exists() and "[box ]" in capsys.readouterr().out
    assert "Periodic box" not in (wd / "05_Back.log").read_text(), "the log holds the last attempt only"


@pytest.mark.parametrize(
    ("stage", "times", "advice"),
    [
        ("05_Back", "9", "restarts used: 2"),
        ("03_Heat", "1", "restarts used: 0"),
        ("07_Prod_001", "1", "restarts used: 0"),
    ],
)
def test_box_restart_limits(a, monkeypatch, capsys, stage, times, advice):
    monkeypatch.setenv("MOCK_BOX_STAGE", stage)
    monkeypatch.setenv("MOCK_BOX_TIMES", times)
    wd = a.build(a.job(md={"max_box_restarts": 2}, gamd=None))
    assert a.run(wd) == 1
    err = capsys.readouterr().err
    assert advice in err and "md.cpu_stages" in err


# ------------------------------------------------------------------------------------------ K and GaMD details
def test_K_gamd_inputs_are_written_at_build_nvt_by_default(a):
    wd = a.build(a.job())
    equil = (wd / "inputs" / "09_GaMD_Equil.in").read_text()
    assert "ntb=1," in equil and "ntp=0," in equil and "barostat" not in equil
    npt = (a.build(a.job(gamd={"ensemble": "npt"})) / "inputs" / "09_GaMD_Equil.in").read_text()
    assert "ntp=1," in npt and "barostat=1," in npt
    assert "inputs/09_GaMD_Equil.in" in (wd / "inputs" / "MANIFEST.sha256").read_text()


def test_a_hand_edited_gamd_input_is_used(a, capsys):
    wd = a.build(a.job())
    f = wd / "inputs" / "09_GaMD_Equil.in"
    f.write_text(f.read_text().replace("sigma0P=6.0", "sigma0P=4.5"))
    assert a.run(wd) == 0
    assert "sigma0P=4.5" in (wd / "09_GaMD_Equil.mdin").read_text()
    assert "hand-edited: inputs/09_GaMD_Equil.in" in capsys.readouterr().out


def test_gamd_start_override(a):
    (a.tmp / "other.rst7").write_text("mock t=7\nother\n")
    wd = a.build(a.job(gamd={"start": "other.rst7"}))
    assert a.run(wd) == 0
    assert arg(a.by_label()["09_GaMD_Equil"], "-c").endswith("other.rst7")


def test_rewritten_boost_parameters_are_kept_aside_and_the_frozen_file_is_restored(a, monkeypatch):
    monkeypatch.setenv("MOCK_REWRITE_GAMD_RESTART", "1")
    wd = a.build(a.job())
    assert a.run(wd) == 0
    for k in (1, 2):
        assert (wd / f"10_GaMD_Prod_00{k}.gamd-restart.dat").read_text().startswith("rewritten")
    assert (wd / "09_GaMD_Equil.gamd-restart.dat").read_text().startswith("Vmax")


def test_missing_boost_parameters_fail_the_equilibration(a, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_NO_GAMD_RESTART", "1")
    wd = a.build(a.job())
    assert a.run(wd) == 1
    assert "gamd-restart.dat was not written" in capsys.readouterr().err
    assert not (wd / "09_GaMD_Equil.done").exists()


# ------------------------------------------------------------------------------------------ saved coordinates
def test_cpptraj_failure_only_warns(a, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_CPPTRAJ_FAIL", "1")
    wd = a.build(a.job(gamd=None, md={"pdb_mask": ":1-8"}))
    assert a.run(wd) == 0
    assert "coords/01_Min.pdb failed" in capsys.readouterr().out
    assert "strip !(:1-8)" in (wd / "coords" / "01_Min.cpptraj.in").read_text()


def test_missing_cpptraj_only_warns(a, capsys):
    d = yaml.safe_load(a.machines.read_text())
    d["testbox"]["engines"]["cpptraj"] = {"path": "/no/such/cpptraj"}
    a.machines.write_text(yaml.safe_dump(d))
    wd = a.build(a.job(gamd=None))
    assert a.run(wd) == 0
    assert "cpptraj not found" in capsys.readouterr().out
    assert (wd / "coords" / "01_Min.rst7").exists() and not (wd / "coords" / "01_Min.pdb").exists()


def test_no_saved_coordinates_when_disabled(a):
    wd = a.build(a.job(gamd=None, md={"save_coords": False}))
    assert a.run(wd) == 0 and not (wd / "coords").exists()


# ------------------------------------------------------------------------------------------ M1 review findings
def test_gamd_lengths_follow_the_production_input(a):
    wd = a.build(a.job())
    f = wd / "inputs" / "10_GaMD_Prod.in"
    f.write_text(f.read_text().replace("dt=0.002", "dt=0.001"))
    assert a.run(wd) == 0
    # 50 ns at 1 fs = 50,000,000 steps in segments of 25 ns = 25,000,000
    assert "nstlim=25000000" in (wd / "10_GaMD_Prod_002.mdin").read_text()


def test_gamd_inputs_with_different_ntave_are_refused(a, capsys):
    wd = a.build(a.job())
    f = wd / "inputs" / "10_GaMD_Prod.in"
    f.write_text(f.read_text().replace("ntave=10000", "ntave=20000"))
    assert a.run(wd) == 1
    assert "ntave differs between" in capsys.readouterr().err
    assert (wd / "09_GaMD_Equil.done").exists() and not (wd / "10_GaMD_Prod_001.done").exists()


def test_the_gate_is_evaluated_again_when_the_segments_were_run_again(a, monkeypatch):
    monkeypatch.setenv("MOCK_RELAX_NS", "80")
    wd = a.build(a.job(md={"prod_ns": 100}))
    assert a.run(wd) == 3
    monkeypatch.delenv("MOCK_RELAX_NS")
    for done in wd.glob("07_Prod_*.done"):
        done.unlink()  # the user runs the same number of segments again
    assert a.run(wd) == 0, "a stored STOP must not survive new data"
    assert "RESULT: PASS" in (wd / "07_Prod.equil_check.txt").read_text()


def test_a_leftover_restart_does_not_count_as_this_run(a, monkeypatch, capsys):
    wd = a.build(a.job(gamd=None))

    def kill(i, stage):
        if stage.name == "06_Calpha":
            raise SimulatedKill()

    with pytest.raises(SimulatedKill):
        a.run(wd, hooks=Hooks(after_stage=kill))
    stale = wd / "07_Prod_001.rst7"
    stale.write_text("mock t=1\nleft over\n")
    os.utime(stale, (time.time() - 3600, time.time() - 3600))
    monkeypatch.setenv("MOCK_NO_RESTART_STAGE", "07_Prod_001")
    assert a.run(wd) == 1
    assert "07_Prod_001.rst7 is older than 07_Prod_001.mdin" in capsys.readouterr().err
    assert not (wd / "07_Prod_001.done").exists()
