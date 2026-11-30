"""The twelve scenarios A-L of gamd_pipeline/tests/run_tests.sh, ported to the `gamd` method (CLAUDE.md §9.3).

The block-level tests (tests/blocks/amber) check the details; these check the method end to end through validate, build, run."""

import time

import pytest
from helpers import Harness

from mdjobs.core import jobdir, registry
from mdjobs.core.errors import ConfigError


@pytest.fixture
def h(tmp_path, monkeypatch):
    for knob in (
        "MOCK_FAIL_STAGE",
        "MOCK_BLOWUP_STAGE",
        "MOCK_SLOW_BLOWUP_STAGE",
        "MOCK_RELAX_NS",
        "MOCK_SLOW_SECONDS",
    ):
        monkeypatch.delenv(knob, raising=False)
    return Harness(tmp_path, registry.get("gamd"), monkeypatch)


SOLUTION_STAGES = [
    "01_Min",
    "02_Min2",
    "03_Heat",
    "04_Density_001",
    "04_Density_002",
    "05_Back",
    "06_Calpha",
    "07_Prod_001",
    "07_Prod_002",
    "09_GaMD_Equil",
    "10_GaMD_Prod_001",
    "10_GaMD_Prod_002",
]


def issues_of(h, mutations):
    return [i for i in jobdir.core_issues(h.load(h.write_job(mutations))) if i.severity == "error"]


def test_A_solution_full_flow(h):
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    assert h.mock_calls() == SOLUTION_STAGES
    assert (wd / "07_Prod.equil_check.txt").exists() and (wd / "10_GaMD_Prod_002.gamd.log").exists()
    progress = registry.get("gamd").progress(wd)
    assert progress.finished and (progress.done, progress.total, progress.unit) == (8, 8, "ns")


def test_B_membrane_full_flow(h):
    h.example = "gamd_membrane.yaml"
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    assert h.mock_calls()[:5] == ["01_Min", "02_Min2", "03_Heat", "04_Heat2", "05_Back"]
    assert "csurften=3" in (wd / "07_Prod_001.mdin").read_text()


def test_C_gate_failure_stops_before_gamd(h, monkeypatch):
    monkeypatch.setenv("MOCK_RELAX_NS", "80")
    wd = h.build(h.write_job({"md.prod_ns": 100, "md.seg_ns": 25, "gate.window_ns": 50}))
    assert h.run(wd) == 3
    assert not (wd / "09_GaMD_Equil.mdin").exists()
    assert registry.get("gamd").progress(wd).verdicts == {"07_gate": "stop"}


def test_D_gate_extension(h, monkeypatch):
    monkeypatch.setenv("MOCK_RELAX_NS", "80")
    wd = h.build(h.write_job({"md.prod_ns": 100, "md.seg_ns": 25, "gate.window_ns": 50, "gate.extend_ns": 100}))
    assert h.run(wd) == 0
    assert len(list(wd.glob("07_Prod_*.done"))) > 4
    progress = registry.get("gamd").progress(wd)
    assert progress.finished and progress.done <= progress.total


def test_E_rerun_skips_everything(h):
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    h.clear_mock_log()
    assert h.run(wd) == 0 and h.mock_calls() == []


def test_F_changed_configuration_is_refused(h):
    p = h.write_job(tag="f")
    wd = h.build(p)
    assert h.run(wd) == 0
    with pytest.raises(ConfigError, match="temp_k"):
        h.build(h.write_job({"md.temp_k": 300.0}, tag="f"))


def test_F_boost_settings_are_frozen_after_the_equilibration(h):
    p = h.write_job(tag="fb")
    wd = h.build(p)
    h.build(h.write_job({"gamd.sigma0p": 5.0}, tag="fb"))  # before 09 ran: allowed, 09/10 are rewritten
    assert "sigma0P=5.0" in (wd / "inputs" / "09_GaMD_Equil.in").read_text()
    assert h.run(wd) == 0
    q = h.write_job({"gamd.sigma0p": 4.0}, tag="fb")
    errors = [i for i in jobdir.core_issues(h.load(q)) if i.severity == "error"]
    assert [i.code for i in errors] == ["gamd-settings-changed"] and "sigma0p: 5.0 -> 4.0" in errors[0].message
    longer = h.write_job({"gamd.sigma0p": 5.0, "gamd.prod_ns": 8}, tag="fb")  # a longer run is fine
    h.build(longer)
    assert h.run(wd) == 0 and (wd / "10_GaMD_Prod_004.done").exists()


def test_G_smoke_runs(h):
    wd = h.build(h.write_job())
    assert h.run(wd, smoke=True) == 0
    assert (wd / "dryrun" / "10_GaMD_Prod_001.done").exists() and not (wd / "01_Min.done").exists()


@pytest.mark.parametrize(
    ("mutations", "code"),
    [
        ({"system.het_residues": "7-9999"}, "range-outside-solute"),
        ({"system.protein_residues": "0-6"}, "range-outside-solute"),
        ({"system.prmtop": "missing.parm7"}, "file-missing"),
        ({"system.nsolute": 500}, "nsolute-range"),
        ({"md.barostat": "mc"}, "gamd-mc"),
        ({"gate.window_ns": 75}, "gate-window"),
        ({"gamd.prep_aves": 20}, "gamd-settings"),
        ({"gamd.start": "nothing.rst7"}, "file-missing"),
    ],
)
def test_H_bad_ranges_and_settings_are_reported_by_validate(h, mutations, code):
    assert code in [i.code for i in issues_of(h, mutations)]


def test_H_missing_required_key(h):
    raw = h.write_job()
    text = raw.read_text().replace("  protein_residues: 1-6\n", "")
    raw.write_text(text)
    with pytest.raises(ConfigError, match="system.protein_residues"):
        h.load(raw)


def test_I_engine_failure(h, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_FAIL_STAGE", "05_Back")
    wd = h.build(h.write_job())
    assert h.run(wd) == 1
    assert "05_Back: engine exited with status 1" in capsys.readouterr().err


def test_J_box_blow_up_is_caught(h, monkeypatch):
    monkeypatch.setenv("MOCK_BLOWUP_STAGE", "09_GaMD")
    wd = h.build(h.write_job({"sanity.watch_s": 3600}))
    assert h.run(wd) == 1
    assert (wd / "09_GaMD_Equil.rst7.FAILED").exists() and not (wd / "09_GaMD_Equil.done").exists()


@pytest.mark.parametrize(("ensemble", "expected"), [("nvt", "ntp=0,"), ("npt", "ntp=1,")])
def test_K_gamd_ensemble(h, ensemble, expected):
    wd = h.build(h.write_job({"gamd.ensemble": ensemble}))
    assert expected in (wd / "inputs" / "10_GaMD_Prod.in").read_text()


def test_L_watchdog(h, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_SLOW_BLOWUP_STAGE", "07_Prod_002")
    monkeypatch.setenv("MOCK_SLOW_SECONDS", "60")
    wd = h.build(h.write_job({"sanity.watch_s": 0.2}))
    start = time.time()
    assert h.run(wd) == 1 and time.time() - start < 45
    assert "[watch] 07_Prod_002" in capsys.readouterr().out


def test_validate_prints_the_residues_at_the_range_edges(h, capsys):
    jobdir.core_issues(h.load(h.write_job()))
    assert "PROT_RES 1-6: first ALA1, last VAL6" in capsys.readouterr().out


def test_progress_counts_simulated_nanoseconds(h):
    from helpers import SimulatedKill

    from mdjobs.core.runner import Hooks

    wd = h.build(h.write_job())

    def stop(i, stage):
        if stage.name == "07_Prod":
            raise SimulatedKill()

    with pytest.raises(SimulatedKill):
        h.run(wd, hooks=Hooks(after_stage=stop))
    progress = registry.get("gamd").progress(wd)
    assert (progress.stage, progress.done, progress.total) == ("07_gate", 4, 8)


def test_gate_window_longer_than_the_production_is_warned_about(h):
    codes = [i.code for i in jobdir.core_issues(h.load(h.write_job({"gate.window_ns": 6, "gate.extend_ns": 4})))]
    assert "gate-window-extension" in codes and "gate-window" not in codes


def test_gamd_stage_names_are_known_to_cpu_stages(h):
    codes = [i.code for i in jobdir.core_issues(h.load(h.write_job({"md.cpu_stages": ["09_GaMD_Equil"]})))]
    assert "cpu-stages-unused" not in codes
    codes = [i.code for i in jobdir.core_issues(h.load(h.write_job({"md.cpu_stages": ["11_Nothing"]})))]
    assert "cpu-stages-unused" in codes


def test_force_over_another_identity_ignores_the_old_boost_settings(h):
    """The old run is moved aside by --force, so its frozen boost settings must not block the build."""
    wd = h.build(h.write_job(tag="fm"))
    assert h.run(wd) == 0
    q = h.write_job({"gamd.sigma0p": 4.0, "md.temp_k": 300.0}, tag="fm")
    h.build(q, force=True)  # asserts that validate reports no error
    assert (wd / ".replaced" / "run-1" / "09_GaMD_Equil.done").is_file() and not (wd / "09_GaMD_Equil.done").exists()
