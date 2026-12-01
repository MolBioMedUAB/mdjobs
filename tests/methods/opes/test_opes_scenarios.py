"""OPES scenarios end to end through validate, build and run on the mock gmx (CLAUDE.md §9.3): full flow, from_state (legacy
and mdjobs sources), the PLUMED variant probe, wall-time stops and resume, signals, the grompp warning policy, the start-up
check, production extension, smoke runs and validate errors."""

import json
import re
import shutil
from pathlib import Path

import pytest
import yaml
from helpers import Harness

from mdjobs.core import jobdir, registry
from mdjobs.core.errors import ConfigError

PREPARATION = ["em1", "em2", "heat", "density", "calpha", "equil"]
FULL_CALLS = [x for s in PREPARATION for x in (f"grompp_{s}", s)] + [
    "grompp_unbiased",
    "ptest",
    "unbiased",
    "grompp_prod",
    "prod",
]


@pytest.fixture
def h(tmp_path, monkeypatch):
    return Harness(tmp_path, registry.get("opes"), monkeypatch, example="opes_full_2d.yaml")


def from_state(h: Harness) -> Harness:
    h.example = "opes_from_state_1d.yaml"
    return h


def mock_argv(h: Harness) -> list[list[str]]:
    return [json.loads(x)["argv"] for x in h.mock_log.read_text().splitlines()] if h.mock_log.exists() else []


def mdp_value(text: str, key: str) -> str:
    m = re.search(rf"(?m)^\s*{key}\s*=\s*([^;\n]*)", text)
    assert m, key
    return m.group(1).strip()


def printed(capsys) -> str:
    """stdout and stderr so far (log.error writes to stderr, the tagged lines to stdout)."""
    captured = capsys.readouterr()
    return captured.out + captured.err


def errors_of(h: Harness, mutations: dict, prepare=None) -> list[str]:
    path = h.write_job(mutations)
    if prepare:
        prepare(path.parent)
    return [i.code for i in jobdir.core_issues(h.load(path)) if i.severity == "error"]


# ----------------------------------------------------------------------------------------------------------- full flow
def test_full_flow(h, capsys):
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    assert h.mock_calls() == FULL_CALLS
    for name in ("prod.gro", "prod.cpt", "COLVAR", "State.data", "Kernels.data", "windows.dat", "unbiased_colvar.dat"):
        assert (wd / name).is_file(), name
    assert (wd / ".prod_done").exists()
    assert (wd / "plumed_variant.txt").read_text() == "HA1 helix.lessthan\n"
    plumed = (wd / "plumed.dat").read_text()
    assert "OPES_METAD_EXPLORE ARG=helix.lessthan,helix2.lessthan" in plumed and not plumed.startswith("RESTART")
    assert "ld-seed                  = 100001" in (wd / "inputs" / "prod.mdp").read_text()
    out = printed(capsys)
    assert "[Fe site] HD1:NE2" in out
    assert not list(wd.glob("grompp_check_*.log")), "the check logs are removed after a passed check"
    progress = registry.get("opes").progress(wd)
    assert progress.finished and progress.unit == "ns" and progress.done == progress.total == 0.008
    # a second run has nothing to do
    h.clear_mock_log()
    assert h.run(wd) == 0 and h.mock_calls() == []


def test_unbiased_run_can_be_skipped(h):
    wd = h.build(h.write_job({"stages.unbiased_ns": 0}))
    assert h.run(wd) == 0
    assert h.mock_calls() == FULL_CALLS[:12] + ["grompp_prod", "ptest", "prod"]
    assert not (wd / "inputs" / "unbiased.mdp").exists() and not (wd / "unbiased.gro").exists()
    grompp_prod = next(a for a in mock_argv(h) if a[0] == "grompp" and a[a.index("-o") + 1] == "prod.tpr")
    assert grompp_prod[grompp_prod.index("-c") + 1] == "equil.gro"


def test_default_barrier(h):
    path = h.write_job()
    raw = yaml.safe_load(path.read_text())
    del raw["opes"]["barrier_kj"]
    path.write_text(yaml.safe_dump(raw))
    wd = h.build(path)
    assert h.run(wd) == 0
    assert "BARRIER=100.0 " in (wd / "plumed.dat").read_text()


# ----------------------------------------------------------------------------------------------------------- from_state
def test_from_state_with_a_legacy_source(h):
    from_state(h)
    wd = h.build(h.write_job())
    source = h.tmp / "j1" / "source_run"
    assert (wd / "inputs" / "start" / "unbiased.cpt").read_bytes() == (source / "unbiased.cpt").read_bytes()
    prod_mdp = (wd / "inputs" / "prod.mdp").read_text()
    assert mdp_value(prod_mdp, "nsteps") == "2000"  # quick prod.ns 0.008 at 4 fs
    assert prod_mdp.endswith("ld-seed                  = 200001\n")  # replica 2
    assert h.run(wd) == 0
    assert h.mock_calls() == ["grompp_prod", "prod"]  # the source's plumed_variant.txt is reused: no probe
    grompp_prod = mock_argv(h)[0]
    assert grompp_prod[grompp_prod.index("-c") + 1] == "unbiased.gro"
    assert grompp_prod[grompp_prod.index("-t") + 1] == "unbiased.cpt" and "-r" not in grompp_prod
    assert (wd / "unbiased.gro").read_bytes() == (source / "unbiased.gro").read_bytes()
    assert "OPES_METAD_EXPLORE ARG=helix.lessthan PACE" in (wd / "plumed.dat").read_text()


def test_from_state_with_an_mdjobs_source(h):
    source_wd = h.build(h.write_job(tag="source"))
    assert h.run(source_wd) == 0
    from_state(h)
    job = {
        "start.from_dir": str(source_wd),
        "prod.ns": 0.012,
        "prod.save_ps": 2,
        "md.temp_k": 300.0,
        "opes.cv1.residues": "2-13",
    }
    wd = h.build(h.write_job(job, tag="replica"))
    prod_mdp = (wd / "inputs" / "prod.mdp").read_text()
    assert mdp_value(prod_mdp, "nsteps") == "3000" and mdp_value(prod_mdp, "nstxout-compressed") == "500"
    assert mdp_value(prod_mdp, "ref-t") == "300"
    assert prod_mdp.count("ld-seed") == 1 and prod_mdp.endswith("ld-seed                  = 200001\n")
    # everything except the rewritten keys is the source's file
    source_mdp = (source_wd / "inputs" / "prod.mdp").read_text()
    strip = lambda t: [x for x in t.splitlines() if not re.match(r"\s*(nsteps|nstxout-compressed|ref-t|ld-seed)\b", x)]  # noqa: E731
    assert strip(prod_mdp) == strip(source_mdp)
    h.clear_mock_log()
    assert h.run(wd) == 0
    assert h.mock_calls() == ["grompp_prod", "prod"]
    assert (wd / "unbiased.cpt").read_bytes() == (source_wd / "unbiased.cpt").read_bytes()


def test_from_state_package_mdp(h):
    from_state(h)
    wd = h.build(h.write_job({"start.mdp_from": "package"}))
    text = (wd / "inputs" / "prod.mdp").read_text()
    assert text.startswith("; template: run_opes_gmx.sh") and mdp_value(text, "nsteps") == "2000"


# ----------------------------------------------------------------------------------------------------------- probe
def test_variant_fallback_to_ha2(h, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_REJECT_VARIANTS", "HA1 helix.lessthan,HA1 helix")
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    assert (wd / "plumed_variant.txt").read_text() == "HA2 helix.lessthan\n"
    assert h.mock_calls().count("ptest") == 3
    assert (wd / "ptest" / "log_HA1_helix.lessthan.txt").exists() and (wd / "ptest" / "log_HA1_helix.txt").exists()
    assert " HA2 GLY " in (wd / "molinfo_helix.pdb").read_text()
    assert "variant HA1 helix rejected" in printed(capsys)


def test_every_variant_rejected_fails(h, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_REJECT_VARIANTS", "HA1 helix.lessthan,HA1 helix,HA2 helix.lessthan,HA2 helix")
    wd = h.build(h.write_job())
    assert h.run(wd) == 1
    assert not (wd / "plumed_variant.txt").exists() and not (wd / "unbiased.cpt").exists()
    assert "ptest/log_*.txt" in printed(capsys)


def test_no_plumed_support(h, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_GMX_NO_PLUMED", "1")
    wd = h.build(h.write_job())
    assert h.run(wd) == 1
    assert (wd / "equil.gro").exists() and "ptest" not in h.mock_calls()
    assert "no -plumed option" in printed(capsys)


# ----------------------------------------------------------------------------------------------------------- wall time
def test_walltime_stop_exits_4_and_resumes_with_restart(h, monkeypatch):
    monkeypatch.setenv("MOCK_WALLTIME_UNITS", "600")  # each mdrun with -maxh advances at most 600 steps
    wd = h.build(h.write_job())
    codes = [h.run(wd) for _ in range(5)]
    assert codes == [4, 4, 4, 4, 0]  # unbiased 600/1000, then 1000 + prod 600/2000, 1200, 1800, 2000
    assert json.loads((wd / "state.json").read_text())["status"] == "finished"
    prod_runs = [a for a in mock_argv(h) if a[0] == "mdrun" and a[a.index("-deffnm") + 1] == "prod"]
    assert len(prod_runs) == 4
    assert "-cpi" not in prod_runs[0] and all(
        a[a.index("-cpi") + 1 :][:2] == ["prod.cpt", "-append"] for a in prod_runs[1:]
    )
    plumed = (wd / "plumed.dat").read_text()
    assert plumed.startswith("RESTART\n") and "STATE_RFILE=State.data" in plumed
    unbiased_runs = [a for a in mock_argv(h) if a[0] == "mdrun" and a[a.index("-deffnm") + 1] == "unbiased"]
    assert len(unbiased_runs) == 2 and "-cpi" in unbiased_runs[1]
    assert all("-maxh" in a for a in prod_runs + unbiased_runs)
    assert h.mock_calls().count("ptest") == 1, "the variant is probed once"
    colvar = [x for x in (wd / "COLVAR").read_text().splitlines() if not x.startswith("#")]
    assert len(colvar) == 5  # the first frame and one row per mdrun: appended, never restarted


def test_walltime_stop_does_not_leave_a_finished_looking_gro(h, monkeypatch):
    monkeypatch.setenv("MOCK_WALLTIME_UNITS", "600")
    wd = h.build(h.write_job())
    assert h.run(wd) == 4
    assert not (wd / "unbiased.gro").exists() and (wd / "unbiased.cpt").exists()
    assert registry.get("opes").progress(wd).stage == "unbiased"


# ----------------------------------------------------------------------------------------------------------- signals
@pytest.mark.parametrize("partial_gro", [False, True])
def test_signal_during_a_stage_then_resume(h, partial_gro):
    wd = h.build(h.write_job())
    env = {"MOCK_SIGNAL_PARENT": "heat"} | ({"MOCK_PARTIAL_GRO": "1"} if partial_gro else {})
    cp = h.run_subprocess(wd, env=env)
    assert cp.returncode == 1, cp.stdout[-2000:] + cp.stderr[-2000:]
    assert "signal" in cp.stdout + cp.stderr
    assert not (wd / "heat.gro").exists() and (wd / "heat.cpt").exists()
    assert (wd / "heat.gro.interrupted").exists() == partial_gro
    assert json.loads((wd / "state.json").read_text())["status"] == "interrupted"
    h.clear_mock_log()
    cp = h.run_subprocess(wd)
    assert cp.returncode == 0, cp.stdout[-2000:] + cp.stderr[-2000:]
    heat = next(a for a in mock_argv(h) if a[0] == "mdrun")
    assert heat[heat.index("-deffnm") + 1] == "heat" and heat[heat.index("-cpi") + 1] == "heat.cpt"
    assert "grompp_heat" not in h.mock_calls(), "heat.tpr is reused"


def test_signal_during_production_exits_4(h):
    wd = h.build(h.write_job())
    cp = h.run_subprocess(wd, env={"MOCK_SIGNAL_PARENT": "prod", "MOCK_PARTIAL_GRO": "1"})
    assert cp.returncode == 4, cp.stdout[-2000:] + cp.stderr[-2000:]
    assert not (wd / "prod.gro").exists() and (wd / "prod.gro.interrupted").exists()
    assert not (wd / ".prod_done").exists()
    assert h.run_subprocess(wd).returncode == 0 and (wd / ".prod_done").exists()


# ----------------------------------------------------------------------------------------------------------- grompp
def test_grompp_extra_warning_refused_and_its_tpr_not_reused(h, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_GROMPP_NET_CHARGE", "1")
    monkeypatch.setenv("MOCK_GROMPP_WARN", "grompp_heat")
    wd = h.build(h.write_job())
    assert h.run(wd) == 1
    out = printed(capsys)
    assert "grompp heat gave 2 warnings, 1 accepted" in out and "engine.maxwarn" in out
    assert not (wd / "heat.tpr").exists() and (wd / "heat.tpr.rejected").exists()
    assert (wd / "grompp_check_heat.log").exists(), "the log of a refused grompp is kept"
    assert (wd / "em2.gro").exists() and "heat" not in h.mock_calls()
    monkeypatch.delenv("MOCK_GROMPP_WARN")
    h.clear_mock_log()
    assert h.run(wd) == 0
    assert h.mock_calls()[:2] == ["grompp_heat", "heat"]


def test_net_charge_accepted_only_when_allowed(h, monkeypatch, capsys):
    monkeypatch.setenv("MOCK_GROMPP_NET_CHARGE", "1")
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    assert "accepted 1 known warning(s): net_charge" in printed(capsys)
    wd = h.build(h.write_job({"system.allowed_grompp_warnings": []}))
    assert h.run(wd) == 1 and h.mock_calls()[-1] == "grompp_em1"
    wd = h.build(h.write_job({"system.allowed_grompp_warnings": [], "engine.maxwarn": 1}))
    assert h.run(wd) == 0


def test_grompp_check_interrupted_runs_grompp_again(h):
    wd = h.build(h.write_job())
    cp = h.run_subprocess(wd, env={"MOCK_KILL_PARENT": "grompp_em1"})
    assert cp.returncode == -9
    assert (wd / "em1.tpr").exists() and (wd / "grompp_check_em1.log").exists()
    h.clear_mock_log()
    assert h.run(wd) == 0
    assert h.mock_calls()[:2] == ["grompp_em1", "em1"]
    assert not (wd / "grompp_check_em1.log").exists()


# ----------------------------------------------------------------------------------------------------------- start-up check
def test_glibcxx_retry_finds_a_newer_libstdcxx(h, monkeypatch, capsys):
    root = h.tmp / "soft"
    lib = root / "gcc-13" / "lib64"
    lib.mkdir(parents=True)
    (root / "gcc-9" / "lib64").mkdir(parents=True)
    (root / "gcc-9" / "lib64" / "libstdc++.so.6").write_bytes(b"\0GLIBCXX_3.4.28\0")
    (lib / "libstdc++.so.6").write_bytes(b"\0GLIBCXX_3.4.32\0")
    monkeypatch.setenv("LIBSEARCH", str(root))
    monkeypatch.setenv("MOCK_GMX_GLIBCXX", str(lib))
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    out = printed(capsys)
    assert f"trying LD_LIBRARY_PATH += {lib}" in out and "gcc-9" not in out


def test_glibcxx_error_without_a_newer_library(h, monkeypatch, capsys):
    monkeypatch.setenv("LIBSEARCH", str(h.tmp / "nothing-here"))
    monkeypatch.setenv("MOCK_GMX_GLIBCXX", str(h.tmp / "lib64"))
    wd = h.build(h.write_job())
    assert h.run(wd) == 1
    out = printed(capsys)
    assert "does not start" in out and "GLIBCXX_3.4.32" in out and "engines.gromacs.modules" in out
    assert h.mock_calls() == []


# ----------------------------------------------------------------------------------------------------------- lengths
def test_longer_production_extends_with_convert_tpr(h, capsys):
    wd = h.build(h.write_job(tag="len"))
    assert h.run(wd) == 0
    first_prod_tpr = (wd / "prod.tpr").read_bytes()
    h.build(h.write_job({"prod.ns": 0.016}, tag="len"))
    h.clear_mock_log()
    assert h.run(wd) == 0
    assert h.mock_calls() == ["convert-tpr", "prod"]
    convert = mock_argv(h)[0]
    assert convert[convert.index("-extend") + 1] == "8" and convert[convert.index("-s") + 1] == "prod.tpr"
    prod = mock_argv(h)[1]
    assert prod[prod.index("-cpi") + 1] == "prod.cpt"
    assert (wd / "prod.tpr.prev1").read_bytes() == first_prod_tpr and (wd / "prod.gro.prev1").exists()
    assert json.loads((wd / "prod.tpr").read_text())["nsteps"] == 4000
    assert (wd / ".prod_done").exists() and (wd / ".prod_target_ps").read_text() == "16.0 16.0\n"
    assert "extending prod.tpr from 0.008 to 0.016 ns" in printed(capsys)
    progress = registry.get("opes").progress(wd)
    assert progress.finished and progress.total == 0.016
    # a shorter length afterwards cannot shorten the run: nothing more to do
    h.build(h.write_job({"prod.ns": 0.008}, tag="len"))
    h.clear_mock_log()
    assert h.run(wd) == 0 and h.mock_calls() == []


def test_a_kill_while_installing_the_extended_tpr_does_not_extend_twice(h, monkeypatch):
    from helpers import SimulatedKill

    from mdjobs.blocks.gromacs import stages as gromacs_stages

    wd = h.build(h.write_job(tag="kx"))
    assert h.run(wd) == 0
    h.build(h.write_job({"prod.ns": 0.016}, tag="kx"))
    real = gromacs_stages.os.replace

    def replace(src, dst):
        if str(src).endswith(".prod_target_ps.new"):  # prod.tpr is already the longer one
            raise SimulatedKill()
        return real(src, dst)

    monkeypatch.setattr(gromacs_stages.os, "replace", replace)
    with pytest.raises(SimulatedKill):
        h.run(wd)
    monkeypatch.setattr(gromacs_stages.os, "replace", real)
    h.clear_mock_log()
    assert h.run(wd) == 0
    assert h.mock_calls() == ["prod"]  # no second convert-tpr
    assert json.loads((wd / "prod.tpr").read_text())["nsteps"] == 4000 and (wd / ".prod_done").exists()


def test_a_hand_edited_prod_mdp_sets_the_recorded_length(h):
    wd = h.build(h.write_job(tag="he"))
    mdp_path = wd / "inputs" / "prod.mdp"
    edited = re.sub(r"(?m)^(nsteps\s*=\s*)\d+", r"\g<1>1000", mdp_path.read_text())  # 4 ps instead of the 8 asked
    mdp_path.write_text(edited)
    assert h.run(wd) == 0
    assert (wd / ".prod_target_ps").read_text() == "4.0 8.0\n"
    assert "convert-tpr" not in h.mock_calls()  # the edit is not undone by an immediate extension
    progress = registry.get("opes").progress(wd)
    assert progress.finished and (progress.done, progress.total) == (0.004, 0.008)
    h.build(h.write_job({"prod.ns": 0.016}, tag="he"))
    h.clear_mock_log()
    assert h.run(wd) == 0 and h.mock_calls() == ["convert-tpr", "prod"]
    convert = mock_argv(h)[0]
    assert convert[convert.index("-extend") + 1] == "12"  # from the 4 ps that were run, up to 16
    assert json.loads((wd / "prod.tpr").read_text())["nsteps"] == 4000


def test_a_length_with_many_digits_is_not_extended_again_and_again(h):
    wd = h.build(h.write_job({"prod.ns": 0.0081234567}, tag="dg"))
    assert h.run(wd) == 0
    h.clear_mock_log()
    assert h.run(wd) == 0 and h.mock_calls() == []


def test_a_from_state_job_does_not_need_its_source_once_built(h):
    from_state(h)
    path = h.write_job(tag="gone")
    wd = h.build(path)
    shutil.move(path.parent / "source_run", path.parent / "moved_away")
    (path.parent / "example.gro").rename(path.parent / "example.gro.moved")
    assert h.run(wd) == 0 and (wd / ".prod_done").exists()


def test_a_changed_source_refuses_a_rebuild_and_an_edited_copy_refuses_a_run(h):
    from_state(h)
    path = h.write_job(tag="chg")
    wd = h.build(path)
    start = path.parent / "source_run" / "unbiased.cpt"
    original = start.read_text()
    start.write_text("another checkpoint\n")
    with pytest.raises(ConfigError, match="sha256_start_cpt"):
        h.build(path)
    start.write_text(original)
    top = wd / "inputs" / "example.top"
    top.write_text(top.read_text() + "; edited\n")
    assert h.run(wd) == 2


def test_inputs_inside_the_job_directory_are_refused(h):
    path = h.write_job(tag="in")
    workdir = h.load(path).job.workdir
    workdir.mkdir(parents=True)
    shutil.copy(path.parent / "example.top", workdir / "example.top")
    q = h.write_job({"system.top": str(workdir / "example.top")}, tag="in")
    assert "input-in-workdir" in [i.code for i in jobdir.core_issues(h.load(q)) if i.severity == "error"]


def test_identity_change_refused(h):
    wd = h.build(h.write_job(tag="idn"))
    assert h.run(wd) == 0
    with pytest.raises(ConfigError):
        h.build(h.write_job({"opes.cv2.residues": "7-13"}, tag="idn"))


# ----------------------------------------------------------------------------------------------------------- smoke
def test_smoke_run_leaves_the_real_run_alone(h):
    wd = h.build(h.write_job({"stages.em1_steps": 3000, "stages.equil_ns": 5, "prod.ns": 200}))
    assert h.run(wd, smoke=True) == 0
    dry = wd / "dryrun"
    assert (dry / ".prod_done").exists() and not (wd / ".prod_done").exists() and not (wd / "em1.gro").exists()
    assert mdp_value((dry / "inputs" / "em1.mdp").read_text(), "nsteps") == "100"
    assert mdp_value((dry / "inputs" / "prod.mdp").read_text(), "nsteps") == "5000"
    assert mdp_value((wd / "inputs" / "prod.mdp").read_text(), "nsteps") == "50000000"
    assert mdp_value((dry / "inputs" / "heat.mdp").read_text(), "annealing-time") == "0 1.6 2"


# ----------------------------------------------------------------------------------------------------------- validate
def test_validate_accepts_the_examples(h):
    assert errors_of(h, {}) == []
    assert errors_of(from_state(h), {}) == []


def test_validate_errors(h):
    assert "residues-outside-protein" in errors_of(h, {"opes.cv1.residues": "2-30"})
    assert "residues-outside-protein" in errors_of(h, {"opes.monitor_ranges": ["40-50"]})
    assert "structure" in errors_of(h, {"system.protein_end_resname": "ZN1"})
    assert "file-missing" in errors_of(h, {"system.top": "missing.top"})

    def drop_solute(d: Path):
        (d / "example.ndx").write_text("[ System ]\n1 2 3\n")

    assert "ndx-groups" in errors_of(h, {}, drop_solute)

    def include(d: Path):
        (d / "posre.itp").write_text("; restraints\n")
        (d / "example.top").write_text('#include "posre.itp"\n')

    assert "top-not-self-contained" in errors_of(h, {}, include)


@pytest.mark.parametrize(
    "mutation, message",
    [
        ({"opes.cv1.residues": "7-2"}, "not above the last"),
        ({"opes.cv1.residues": "2-5"}, "at least 6 residues"),
        ({"opes.cv1.residues": "two-seven"}, "must look like"),
        ({"prod.seed": -5}, "seed must be"),
        ({"start.mode": "from_state"}, "needs start.from_dir"),
        ({"start.prefix": "prod"}, "collide"),
        ({"engine.gpu_flags": "-nb 'gpu"}, "closing quotation"),
    ],
)
def test_schema_errors(h, mutation, message):
    with pytest.raises(ConfigError, match=message):
        h.load(h.write_job(mutation))


def test_validate_from_state_errors(h):
    from_state(h)

    def no_variant(d: Path):
        (d / "source_run" / "plumed_variant.txt").unlink()

    assert "source-file" in errors_of(h, {}, no_variant)

    def bad_variant(d: Path):
        (d / "source_run" / "plumed_variant.txt").write_text("HA3 helix\n")

    assert "source-variant" in errors_of(h, {}, bad_variant)

    def no_mdp(d: Path):
        shutil.rmtree(d / "source_run" / "mdp")

    assert "source-mdp" in errors_of(h, {}, no_mdp)
    assert "source-missing" in errors_of(h, {"start.from_dir": "nowhere"})

    def cut_gro(d: Path):
        gro = d / "source_run" / "unbiased.gro"
        gro.write_text("".join(gro.read_text().splitlines(keepends=True)[:20]))

    assert "source-gro" in errors_of(h, {}, cut_gro)
