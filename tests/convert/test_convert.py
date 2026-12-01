"""`mdjobs convert` (M6): the ports give the same files and output as the legacy helpers, with stand-ins for ParmEd and
scipy.interpolate (neither is installed for the tests). ParmEd's own behaviour is not tested here."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import REPO
from typer.testing import CliRunner

from mdjobs.cli import app
from mdjobs.convert import amber2gmx, check_topology

HELPERS = REPO / "opes_pipeline" / "helpers"
FAKE_PARMED = REPO / "tests" / "fixtures" / "fake_parmed"
FAKE_SCIPY = REPO / "tests" / "fixtures" / "fake_scipy"
runner = CliRunner()


def protein_residue(i):
    return ["ALA", [["N", "N", 7], ["H", "H", 1], ["CA", "CX", 6], ["CB", "CT", 6], ["C", "C", 6], ["O", "O", 8]]]


def spec(metals=True):
    residues = [protein_residue(i) for i in range(4)]
    protein_atoms = 6 * 4
    molecules = []
    if metals:
        residues += [
            ["FE1", [["FE", "FE", 26]]],
            ["WT1", [["OW", "OW", 8], ["HW", "HW", 1]]],
            ["CA", [["CA", "C0", 20]]],
        ]
        molecules.append(["system1", 7, 1])
    else:
        molecules.append(["system1", 4, 1])
    residues += [["K+", [["K+", "K+", 19]]]]
    residues += [["WAT", [["OW", "OW", 8], ["HW1", "HW", 1], ["HW2", "HW", 1]]] for _ in range(3)]
    molecules += [["K+", 1, 1], ["WAT", 1, 3]]
    cmaps = [[[4, 6, 8, 9, 10], 0], [[10, 12, 14, 15, 16], 1], [[16, 18, 20, 21, 22], 0]]
    assert max(max(ids) for ids, _ in cmaps) < protein_atoms
    return {"residues": residues, "molecules": molecules, "cmaps": cmaps, "cmap_types": 2}


@pytest.mark.parametrize("extra", [[], ["--no-posres"], ["--fc", "10"]])
def test_amber2gmx_writes_what_the_legacy_converter_writes(tmp_path, monkeypatch, capsys, extra):
    (tmp_path / "m.json").write_text(json.dumps(spec()))
    env = dict(os.environ, PYTHONPATH=str(FAKE_PARMED), PYTHONDONTWRITEBYTECODE="1")
    args = ["--prmtop", "m.json", "--rst7", "m.rst7", *extra]
    legacy = subprocess.run(
        [sys.executable, str(HELPERS / "amber2gmx.py"), *args, "--prefix", "old"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(FAKE_PARMED))
    monkeypatch.delitem(sys.modules, "parmed", raising=False)
    amber2gmx.main([*args, "--prefix", "new"])
    assert capsys.readouterr().out == legacy.stdout.replace("old.", "new.")
    for ext in ("top", "gro", "ndx"):
        assert (tmp_path / f"new.{ext}").read_text() == (tmp_path / f"old.{ext}").read_text(), ext
    if not extra:
        top = (tmp_path / "new.top").read_text()
        assert "#ifdef POSRES_CA" in top and "CX_0" in top and "CX_1" in top
    with pytest.raises(SystemExit, match="not overwriting"):
        amber2gmx.main([*args, "--prefix", "new"])


def test_amber2gmx_without_a_metal_site(tmp_path, monkeypatch, capsys):
    (tmp_path / "m.json").write_text(json.dumps(spec(metals=False)))
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(FAKE_PARMED))
    monkeypatch.delitem(sys.modules, "parmed", raising=False)
    amber2gmx.main(["--prmtop", "m.json", "--rst7", "x"])
    assert "solute atoms 24, protein atoms 24" in capsys.readouterr().out


def test_amber2gmx_without_parmed_says_so(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "parmed", None)
    with pytest.raises(SystemExit, match="needs ParmEd"):
        amber2gmx.main(["--prmtop", "a", "--rst7", "b"])


def write_check_inputs(d: Path) -> list[str]:
    top = """[ defaults ]
1 2 yes 0.5 0.8333

[ atomtypes ]
CT 6 12.0 0.0 A 0.34 0.45
O 8 16.0 0.0 A 0.30 0.88

[ cmaptypes ]

[ moleculetype ]
; Name nrexcl
mol 3

[ atoms ]
1 CT 1 ALA A 1 0.25 12.0
2 CT 1 ALA B 2 -0.10 12.0
3 CT 1 ALA C 3 0.10 12.0
4 O 1 ALA D 4 -0.25 16.0

[ bonds ]
1 2 1 0.1500 250000
2 3 1 0.1520 260000
3 4 1 0.1230 480000

[ angles ]
1 2 3 1 111.0 520.0
2 3 4 1 120.0 670.0

[ dihedrals ]
1 2 3 4 9 180.0 4.60 2

[ pairs ]
1 4 1

[ system ]
test

[ molecules ]
mol 1
"""
    (d / "t.top").write_text(top)
    atoms = [(0.100, 0.100, 0.100), (0.250, 0.110, 0.100), (0.300, 0.250, 0.120), (0.420, 0.260, 0.180)]
    gro = "t\n    4\n" + "".join(
        f"{1:5d}{'ALA':<5s}{n:>5s}{i:5d}{x:8.3f}{y:8.3f}{z:8.3f}\n"
        for i, (n, (x, y, z)) in enumerate(zip("ABCD", atoms, strict=True), 1)
    )
    (d / "t.gro").write_text(gro + "   2.00000   2.00000   2.00000\n")
    (d / "t.json").write_text(json.dumps({"BOND": 1, "ANGLE": 2, "DIHED": 3, "VDW14": 4, "EEL14": 5, "CMAP": 0}))
    return ["t.top", "t.gro", "t.json"]


def test_check_topology_prints_what_the_legacy_check_prints(tmp_path, monkeypatch, capsys):
    args = write_check_inputs(tmp_path)
    env = dict(os.environ, PYTHONPATH=str(FAKE_SCIPY), PYTHONDONTWRITEBYTECODE="1")
    legacy = subprocess.run(
        [sys.executable, str(HELPERS / "check_topology.py"), *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    monkeypatch.chdir(tmp_path)
    check_topology.main(args)
    assert capsys.readouterr().out == legacy.stdout
    assert "OVERALL" in legacy.stdout


def test_convert_commands_pass_their_arguments_on(tmp_path, monkeypatch):
    args = write_check_inputs(tmp_path)
    monkeypatch.chdir(tmp_path)
    r = runner.invoke(app, ["convert", "check-topology", *args])
    assert r.exit_code == 0 and "OVERALL" in r.output, r.output
    r = runner.invoke(app, ["convert", "amber2gmx", "--help"])
    assert r.exit_code == 0 and "--metal-residues" in r.output
