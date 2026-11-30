"""Byte parity of the ported helpers with the golden outputs of the legacy scripts (tests/golden)."""

import importlib.util
import sys
from pathlib import Path

import pytest

from mdjobs.blocks.amber import boost, gate, render, topology
from mdjobs.core.errors import ConfigError

REPO = Path(__file__).resolve().parents[3]
GOLD = REPO / "tests" / "golden"
FIX = REPO / "tests" / "fixtures" / "legacy"


def _capture():
    spec = importlib.util.spec_from_file_location("capture_golden", GOLD / "capture_golden.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["capture_golden"] = mod
    spec.loader.exec_module(mod)
    return mod


CASES = {c.key: c for c in _capture()._cases()}


def keys(tool, ok=True):
    out = []
    for key, case in CASES.items():
        if case.tool == tool and (int((GOLD / key / "exit_code.txt").read_text()) == 0) == ok:
            out.append(key)
    return out


def spec_from_env(env):
    return render.RenderSpec(
        system_type=env["SYSTEM"],
        protein_residues=env["PROT_RES"],
        het_residues=env["HET_RES"],
        nsolute=int(env["NSOLUTE"]),
        temp_k=float(env["TEMP"]),
        cut_a=float(env["CUT"]),
        barostat=env["BAROSTAT"],
        prod_ns=int(env["PROD_NS"]),
        traj_ps=float(env["TRAJ_PS"]),
    )


def test_templates_are_byte_identical_to_the_legacy_ones():
    for system in ("solution", "membrane"):
        legacy = REPO / "gamd_pipeline" / "templates" / system
        ported = render.TEMPLATES / system
        assert sorted(p.name for p in legacy.glob("*.in")) == sorted(p.name for p in ported.glob("*.in"))
        for f in legacy.glob("*.in"):
            assert (ported / f.name).read_bytes() == f.read_bytes(), f"{system}/{f.name}"


@pytest.mark.parametrize("key", keys("render_inputs"))
def test_render_matches_golden(key, tmp_path):
    render.render_inputs(spec_from_env(CASES[key].env), tmp_path)
    golden = {p.name: p.read_bytes() for p in (GOLD / key / "files" / "inputs").glob("*.in")}
    assert golden and {p.name: p.read_bytes() for p in tmp_path.glob("*.in")} == golden


def gamd_args(case):
    """The golden case's legacy command line as arguments of the port."""
    args = case.args
    value = lambda flag, default=None: args[args.index(flag) + 1] if flag in args else default  # noqa: E731
    return (
        dict(
            mode=value("--mode", "dual"),
            sigma0p=float(value("--sigma0P", 6.0)),
            sigma0d=float(value("--sigma0D", 6.0)),
            ie=int(value("--iE", 1)),
            cmd_aves=int(value("--cmd-aves", 10)),
            eb_aves=int(value("--eb-aves", 10)),
            prep_aves=int(value("--prep-aves", 2)),
            ensemble=value("--ensemble", "npt"),
            ntave=int(value("--ntave")) if "--ntave" in args else None,
        ),
        float(value("--traj-ps", 100.0)),
        value("--equil-name", "09_GaMD_Equil"),
        value("--prod-name", "10_GaMD_Prod"),
    )


@pytest.mark.parametrize("key", keys("gamd_inputs"))
def test_gamd_inputs_match_golden(key, tmp_path):
    case = CASES[key]
    render.render_inputs(spec_from_env(case.pre[0].env), tmp_path)
    options, traj_ps, equil_name, prod_name = gamd_args(case)
    natom = topology.read_parm7(FIX / "mini.parm7").natom
    result = boost.derive_gamd_inputs((tmp_path / "07_Prod.in").read_text(), natom, traj_ps=traj_ps, **options)
    assert result.equil == (GOLD / key / "files" / "gamd" / f"{equil_name}.in").read_text()
    assert result.prod == (GOLD / key / "files" / "gamd" / f"{prod_name}.in").read_text()
    assert result.summary + "\n" == (GOLD / key / "stdout.txt").read_text()
    assert bool(result.warnings) == ("[warn]" in (GOLD / key / "stderr.txt").read_text())


def test_gamd_refuses_a_long_time_step(tmp_path):
    render.render_inputs(spec_from_env(CASES["gamd_inputs/error_dt_too_long"].pre[0].env), tmp_path)
    text = (tmp_path / "07_Prod.in").read_text().replace("dt=0.002", "dt=0.004")
    with pytest.raises(ConfigError, match="without HMR"):
        boost.derive_gamd_inputs(text, 47, traj_ps=100)


@pytest.mark.parametrize("name", ["check_ok", "check_het_none", "check_outside_solute"])
def test_range_check_matches_golden(name):
    case = CASES[f"topo_info/{name}"]
    top = topology.read_parm7(FIX / case.args[0])
    lines, ok = topology.check_ranges(top, case.args[2], case.args[3])
    assert "\n".join(lines) + "\n" == (GOLD / case.key / "stdout.txt").read_text()
    assert ok == (int((GOLD / case.key / "exit_code.txt").read_text()) == 0)


@pytest.mark.parametrize("name", ["summary", "summary_interleaved_solvent"])
def test_summary_matches_golden(name):
    case = CASES[f"topo_info/{name}"]
    top = topology.read_parm7(FIX / case.args[0])
    assert "\n".join(topology.summary(top, case.args[0])) + "\n" == (GOLD / case.key / "stdout.txt").read_text()


def test_nsolute_matches_golden():
    top = topology.read_parm7(FIX / "mini.parm7")
    assert f"{topology.detect_nsolute(top)}\n" == (GOLD / "topo_info/nsolute/stdout.txt").read_text()
    for bad in ("interleaved.parm7", "nosolvent.parm7"):
        with pytest.raises(ConfigError, match="set system.nsolute"):
            topology.detect_nsolute(topology.read_parm7(FIX / bad))


@pytest.mark.parametrize(
    "name", ["pass", "fail_drift", "fail_temperature", "not_evaluable_short", "not_evaluable_empty_block"]
)
def test_gate_matches_golden(name):
    case = CASES[f"check_equil/{name}"]
    source = FIX / next(iter(case.copy))
    value = lambda flag, default: float(case.args[case.args.index(flag) + 1]) if flag in case.args else default  # noqa: E731
    code, text = gate.evaluate(
        gate.load_series(sorted(source.glob("07_Prod_*.out"))),
        value("--window-ns", 75.0),
        int(value("--blocks", 6)),
        value("--temp", 310.0),
    )
    assert code == int((GOLD / case.key / "exit_code.txt").read_text())
    assert text + "\n" == (GOLD / case.key / "stdout.txt").read_text()
    table = GOLD / case.key / "files" / "equil_check.txt"
    if table.exists():
        assert text + "\n" == table.read_text()


def test_gate_from_a_series_with_an_end_time_matches_golden():
    case = CASES["check_equil/pass_from_tsv_end_ns"]
    rows = [
        [float(x) for x in line.split()[:5]]
        for line in (FIX / "series.tsv").read_text().splitlines()
        if not line.startswith("#")
    ]
    code, text = gate.evaluate(rows, 60.0, 5, 310.0, end_ns=90.0)
    assert code == 0 and text + "\n" == (GOLD / case.key / "stdout.txt").read_text()
