"""The general `plumed:` block: the plumed.dat it writes, atom selections, validate errors, identity and full mock runs."""

import pytest
import yaml
from helpers import Harness

from mdjobs.core import jobdir, registry

EXAMPLE = "opes_plumed_cvs.yaml"
CA = {2: 10, 13: 87}  # residue -> CA atom number in the placeholder .gro (checked in test_plumed_dat)


@pytest.fixture
def h(tmp_path, monkeypatch):
    return Harness(tmp_path, registry.get("opes"), monkeypatch, example=EXAMPLE)


def edited(h: Harness, change, name: str = "j1", prepare=None):
    """A job file whose parsed YAML went through `change` (lists cannot be edited with dotted keys)."""
    path = h.write_job(tag=name)
    raw = yaml.safe_load(path.read_text())
    change(raw)
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    if prepare:
        prepare(path.parent)
    return path


def errors(h: Harness, change, **kw) -> str:
    path = edited(h, change, **kw)
    try:
        issues = jobdir.core_issues(h.load(path))
    except Exception as e:  # a schema error
        return str(e)
    return " ".join(f"{i.code} {i.message}" for i in issues if i.severity == "error")


def test_plumed_dat(h):
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    lines = (wd / "plumed.dat").read_text().splitlines()
    atoms = (wd / "inputs" / "example.gro").read_text().splitlines()[2:]
    for residue, serial in CA.items():
        assert atoms[serial - 1][:5].strip() == str(residue) and atoms[serial - 1][10:15].strip() == "CA"
    assert lines[0].startswith("WHOLEMOLECULES ENTITY0=1-")
    assert lines[1] == "MOLINFO MOLTYPE=protein STRUCTURE=molinfo_helix.pdb"
    assert f"d_ends: DISTANCE ATOMS={CA[2]},{CA[13]}" in lines
    assert any(x.startswith("contacts: COORDINATION GROUPA=") and x.endswith("R_0=0.8") for x in lines)
    assert any(x.startswith("phi: TORSION ATOMS=") and x.count(",") == 3 for x in lines)
    assert any(x.startswith("rg: GYRATION TYPE=RADIUS ATOMS=") for x in lines)
    assert (
        "opes: OPES_METAD ARG=d_ends,helix.lessthan PACE=500 BARRIER=40.0 TEMP=310.0 SIGMA=ADAPTIVE FILE=Kernels.data "
        "STATE_WFILE=State.data STATE_WSTRIDE=5000" in lines
    )
    assert "wall1: UPPER_WALLS ARG=d_ends AT=3.0 KAPPA=200.0" in lines
    assert (
        "PRINT STRIDE=500 ARG=d_ends,contacts,phi,rg,helix.lessthan,opes.bias,opes.rct,opes.zed,opes.neff,opes.nker,"
        "wall1.bias FILE=COLVAR" in lines
    )
    assert (wd / "COLVAR").is_file() and (wd / "unbiased_colvar.dat").is_file()
    h.clear_mock_log()
    assert h.run(wd) == 0 and h.mock_calls() == []


def test_without_alpharmsd_and_with_an_rmsd_reference_and_groups(h):
    def change(raw):
        raw["plumed"]["cvs"] = [
            {"name": "fit", "type": "rmsd", "reference": "ref.pdb"},
            {"name": "d", "type": "distance", "a": {"group": "Solute"}, "b": {"resname": "ALA", "atoms": "CA"}},
        ]
        raw["plumed"]["bias"] = {
            "opes": {"type": "opes_explore", "args": ["d"], "barrier_kj": 30, "pace": 500, "sigma": [0.05]},
            "restraints": [{"arg": "fit", "at": 0.1, "kappa": 100}],
        }

    path = edited(h, change, prepare=lambda d: (d / "ref.pdb").write_text("END\n"))
    wd = h.build(path)
    assert (wd / "inputs" / "ref.pdb").is_file()
    assert h.run(wd) == 0
    text = (wd / "plumed.dat").read_text()
    assert "fit: RMSD REFERENCE=inputs/ref.pdb TYPE=OPTIMAL" in text and "d_a: COM ATOMS=1,2," in text
    assert "OPES_METAD_EXPLORE ARG=d PACE=500 BARRIER=30.0 TEMP=310.0 SIGMA=0.05 " in text
    assert "restraint1: RESTRAINT ARG=fit AT=0.1 KAPPA=100.0" in text
    assert "MOLINFO" not in text and not (wd / "molinfo_helix.pdb").exists()
    assert "REFERENCE=../inputs/ref.pdb" in (wd / "ptest" / "plumed.dat").read_text()  # the probe runs in ptest/


def test_a_wall_time_stop_resumes_with_the_saved_state(h, monkeypatch):
    wd = h.build(h.write_job({"stages.unbiased_ns": 0}))
    monkeypatch.setenv("MOCK_WALLTIME_UNITS", "1000")
    assert h.run(wd) == 4
    monkeypatch.delenv("MOCK_WALLTIME_UNITS")
    assert h.run(wd) == 0
    text = (wd / "plumed.dat").read_text()
    assert text.startswith("RESTART\n") and "STATE_RFILE=State.data" in text


@pytest.mark.parametrize(
    "change, expected",
    [
        (lambda r: r.update(opes={"barrier_kj": 100}), "not both"),
        (lambda r: r["plumed"]["bias"]["opes"].update(args=["nope"]), "unknown CV"),
        (lambda r: r["plumed"]["bias"]["opes"].update(sigma_min=[0.1]), "one positive value per biased CV"),
        (lambda r: r["plumed"]["cvs"][0].update(name="opes"), "not a usable CV name"),
        (lambda r: r["plumed"]["cvs"][1].update(name="d_ends_a"), "centres of mass"),
        (lambda r: r["plumed"]["cvs"][0].update(a={"residue": 99}), "no residue 99"),
        (lambda r: r["plumed"]["cvs"][0].update(a={"residue": 2, "atoms": "XX"}), "no atom named XX"),
        (lambda r: r["plumed"]["cvs"][0].update(a={"group": "Nope"}), "no group 'Nope'"),
        (lambda r: r["plumed"]["cvs"][2]["atoms"].__setitem__(0, {"residue": 2}), "must be one atom"),
        (lambda r: r["plumed"]["cvs"].append({"name": "f", "type": "rmsd", "reference": "no.pdb"}), "does not exist"),
        (lambda r: r["plumed"]["bias"]["opes"].pop("barrier_kj"), "barrier_kj"),
    ],
)
def test_validate_refuses(h, change, expected):
    assert expected in errors(h, change)


def test_identity_follows_cvs_and_bias_but_not_output_frequency(h):
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    path = h.tmp / "j1" / EXAMPLE

    def rebuild(change):
        raw = yaml.safe_load(path.read_text())
        change(raw)
        path.write_text(yaml.safe_dump(raw, sort_keys=False))
        return h.build(path)

    rebuild(lambda r: r["plumed"]["print"].update(stride=100))
    rebuild(lambda r: r["plumed"]["bias"]["opes"].update(state_stride=1000))
    with pytest.raises(Exception, match="plumed"):
        rebuild(lambda r: r["plumed"]["bias"]["walls"][0].update(at=2.5))


def test_from_state(h):
    def change(raw):
        raw["start"] = {"mode": "from_state", "from_dir": "source_run", "prefix": "unbiased"}
        raw["stages"] = {}

    wd = h.build(edited(h, change))
    assert h.run(wd) == 0
    assert (wd / "COLVAR").is_file() and "OPES_METAD ARG=d_ends" in (wd / "plumed.dat").read_text()
