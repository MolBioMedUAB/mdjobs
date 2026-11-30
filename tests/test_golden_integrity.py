"""The golden outputs of the legacy helpers (CLAUDE.md §9.1) still match what the legacy scripts produce today.

Re-runs every case of tests/golden/capture_golden.py in temp dirs (stdlib helpers + numpy for gamd_reweight; no MD engine) and
compares byte for byte. A failure means either a legacy script changed (rule 1: it must not) or the capture is not reproducible."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

GOLD = Path(__file__).parent / "golden"


@pytest.fixture(scope="module")
def cap():
    spec = importlib.util.spec_from_file_location("capture_golden", GOLD / "capture_golden.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["capture_golden"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_manifest_covers_every_required_helper_and_scenario():
    man = json.loads((GOLD / "MANIFEST.json").read_text())
    tools = {k.split("/")[0] for k in man["cases"]}
    assert tools == {"render_inputs", "gamd_inputs", "check_equil", "make_plumed", "topo_info", "gamd_reweight"}
    names = set(man["cases"])
    required = [
        "render_inputs/solution_berendsen",
        "render_inputs/membrane_berendsen",
        "render_inputs/solution_mc",
        "render_inputs/membrane_mc",
        "gamd_inputs/solution_nvt_dual",
        "gamd_inputs/solution_npt_dual_default_ensemble",
        "check_equil/pass",
        "check_equil/fail_drift",
        "check_equil/not_evaluable_short",
        "make_plumed/1d_default",
        "make_plumed/2d",
        "make_plumed/1d_monitor_ranges",
        "make_plumed/windows_only",
        "make_plumed/unbiased_monitor",
        "make_plumed/restart",
        "topo_info/summary",
        "topo_info/check_ok",
        "gamd_reweight/prep",
        "gamd_reweight/pmf_cumulant",
        "gamd_reweight/pmf_exp",
    ]
    assert not [r for r in required if r not in names]
    assert {
        man["cases"]["check_equil/pass"]["exit"],
        man["cases"]["check_equil/fail_drift"]["exit"],
        man["cases"]["check_equil/not_evaluable_short"]["exit"],
    } == {0, 1, 2}


def test_every_golden_directory_is_in_the_manifest():
    man = json.loads((GOLD / "MANIFEST.json").read_text())
    on_disk = {f"{p.parent.name}/{p.name}" for p in GOLD.glob("*/*") if (p / "exit_code.txt").exists()}
    assert on_disk == set(man["cases"])


def test_manifest_hashes_match_the_stored_files():
    import hashlib

    man = json.loads((GOLD / "MANIFEST.json").read_text())
    for key, c in man["cases"].items():
        for rel, h in c["files"].items():
            assert hashlib.sha256((GOLD / key / "files" / rel).read_bytes()).hexdigest() == h, f"{key}/{rel}"


def test_legacy_helpers_still_reproduce_the_golden_outputs(cap, capsys):
    rc = cap.main([])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "golden check: OK" in out


@pytest.mark.parametrize(
    ("golden", "new", "ok"),
    [
        ("pmf 1.23456 3\n", "pmf 1.23456 3\n", True),
        ("pmf 1.23456 3\n", "pmf 1.23457 3\n", True),  # one unit in the last digit
        ("sd 9.99\n", "sd 10.00\n", True),
        ("pmf 1.23456 3\n", "pmf 1.23458 3\n", False),  # two units
        ("pmf 1.23456 3\n", "pmf 1.2346 3\n", False),  # other number of decimals
        ("pmf 1.23456 3\n", "pmf 1.23456 4\n", False),  # integers are exact
        ("pmf 1.23456 3\n", "PMF 1.23456 3\n", False),  # text is exact
        ("pmf nan\n", "pmf 0.00000\n", False),
        ("1.0\n", "1.0\n2.0\n", False),
    ],
)
def test_tolerant_comparison_allows_only_the_last_digit(cap, golden, new, ok):
    assert cap.close_text(golden, new) is ok


def test_only_gamd_reweight_is_tolerant(cap):
    assert cap.same("gamd_reweight", b"1.23456", b"1.23457")
    assert not cap.same("check_equil", b"1.23456", b"1.23457")


def test_stored_stderr_does_not_depend_on_the_checkout(cap):
    for f in GOLD.glob("*/*/stderr.txt"):
        text = f.read_text()
        assert str(cap.REPO) not in text and "site-packages" not in text and "Traceback" not in text, f


def test_portable_stderr(cap):
    trace = (
        'Traceback (most recent call last):\n  File "/x/y.py", line 3, in <module>\n    f()\n    ^^^\nStopIteration\n'
    )
    assert cap.portable_stderr(trace) == "StopIteration\n"
    warning = "/a/numpy/x.py:19: RuntimeWarning: Degrees of freedom <= 0 for slice.\n  var = nanvar(a)\n"
    assert cap.portable_stderr(warning) == "RuntimeWarning: Degrees of freedom <= 0 for slice.\n"
    assert cap.portable_stderr("[warn] uses barostat=2\n") == "[warn] uses barostat=2\n"
