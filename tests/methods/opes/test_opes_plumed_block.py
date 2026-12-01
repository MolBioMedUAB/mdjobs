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


METAD = {"args": ["d_ends"], "sigma": [0.05], "height_kj": 1.2, "pace": 500, "biasfactor": 10}
SCHEDULE = [{"step": 0, "at": 1.0, "kappa": 0}, {"step": 1000, "at": 2.0, "kappa": 500}]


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
        (lambda r: r["plumed"]["bias"].update(metad=METAD), "not both"),
        (lambda r: r["plumed"].update(bias={"walls": []}), "needs opes, metad or a moving restraint"),
        (lambda r: r["plumed"]["bias"].update(moving=[{"arg": "rg", "schedule": SCHEDULE[::-1]}]), "must increase"),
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


@pytest.mark.parametrize(
    "bias, state, line",
    [
        (
            {"metad": METAD},
            "HILLS",
            "metad: METAD ARG=d_ends SIGMA=0.05 HEIGHT=1.2 PACE=500 BIASFACTOR=10.0 TEMP=310.0 FILE=HILLS",
        ),
        (
            {"moving": [{"arg": "d_ends", "schedule": SCHEDULE}]},
            None,
            "moving1: MOVINGRESTRAINT ARG=d_ends STEP0=0 AT0=1.0 KAPPA0=0.0 STEP1=1000 AT1=2.0 KAPPA1=500.0",
        ),
    ],
)
def test_metad_and_moving_restraint_stop_and_resume(h, monkeypatch, bias, state, line):
    def change(raw):
        raw["plumed"]["bias"] = bias
        raw["stages"]["unbiased_ns"] = 0

    wd = h.build(edited(h, change))
    monkeypatch.setenv("MOCK_WALLTIME_UNITS", "1000")
    assert h.run(wd) == 4
    assert state is None or (wd / state).is_file()
    assert not (wd / "State.data").exists()
    monkeypatch.delenv("MOCK_WALLTIME_UNITS")
    assert h.run(wd) == 0
    text = (wd / "plumed.dat").read_text()
    assert text.startswith("RESTART\n") and line in text.splitlines()
    assert not (wd / ".replaced").exists(), "the second job continued instead of starting production again"


def test_a_source_without_alpharmsd_cannot_start_an_alpharmsd_job(h):
    def change(raw):
        raw["start"] = {"mode": "from_state", "from_dir": "source_run", "prefix": "unbiased"}
        raw["stages"] = {}

    def never_tested(d):
        (d / "source_run" / "plumed_variant.txt").write_text("HA1 none\n")

    assert "never tested" in errors(h, change, prepare=never_tested)


def test_pace_is_not_identity(h):
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    path = h.tmp / "j1" / EXAMPLE
    raw = yaml.safe_load(path.read_text())
    raw["plumed"]["bias"]["opes"]["pace"] = 1000
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    h.build(path)


def test_a_duplicated_index_group_is_refused_when_a_cv_selects_it(h):
    def twice(d):
        with open(d / "example.ndx", "a") as fh:
            fh.write("[ LIG ]\n1 2\n[ LIG ]\n3\n")

    assert errors(h, lambda r: None, prepare=twice) == ""
    use = lambda r: r["plumed"]["cvs"][0].update(a={"group": "LIG"})  # noqa: E731
    assert "more than one group 'LIG'" in errors(h, use, name="j2", prepare=twice)


@pytest.mark.parametrize("name", ["open state.pdb", "ref{1}.pdb"])
def test_reference_names_plumed_cannot_read(h, name):
    change = lambda r: r["plumed"]["cvs"].append({"name": "f", "type": "rmsd", "reference": name})  # noqa: E731
    assert "reference-name" in errors(h, change, prepare=lambda d: (d / name).write_text("END\n"))


def test_validate_names_the_key_of_a_reference_inside_the_job_directory(h):
    path = edited(h, lambda r: r["plumed"]["cvs"].append({"name": "f", "type": "rmsd", "reference": "ref.pdb"}))
    raw = yaml.safe_load(path.read_text())
    wd = h.load(path).job.workdir
    wd.mkdir(parents=True)
    (wd / "ref.pdb").write_text("END\n")
    raw["plumed"]["cvs"][-1]["reference"] = str(wd / "ref.pdb")
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    keys = [i for i in jobdir.core_issues(h.load(path)) if i.code == "input-in-workdir"]
    assert keys and "plumed.cvs.f.reference" in str(keys[0])


def test_metad_resume_warns_only_when_hills_may_not_match_the_checkpoint(h, monkeypatch, capsys):
    def change(raw):
        raw["plumed"]["bias"] = {"metad": METAD}
        raw["stages"]["unbiased_ns"] = 0

    def stopped(name):
        wd = h.build(edited(h, change, name=name))
        monkeypatch.setenv("MOCK_WALLTIME_UNITS", "1000")
        assert h.run(wd) == 4
        monkeypatch.delenv("MOCK_WALLTIME_UNITS")
        capsys.readouterr()
        return wd

    assert h.run(stopped("clean")) == 0
    assert "HILLS may not match" not in capsys.readouterr().out
    wd = stopped("killed")
    with open(wd / "HILLS", "a") as fh:
        fh.write("99999.0 1.0\n")  # hills deposited after the checkpoint, as after a killed job
    assert h.run(wd) == 0
    out = capsys.readouterr().out
    assert "HILLS may not match prod.cpt" in out and "Last HILLS time: 99999.0" in out


@pytest.mark.parametrize("runner_killed", [False, True])
def test_extending_a_finished_metad_run_does_not_warn(h, capsys, runner_killed):
    def change(raw, factor=1):
        raw["plumed"]["bias"] = {"metad": METAD}
        raw["stages"]["unbiased_ns"] = 0
        raw["prod"]["ns"] *= factor

    wd = h.build(edited(h, change, name="done"))
    assert h.run(wd) == 0
    if runner_killed:  # after the engine ended, before the runner recorded anything
        (wd / ".prod_done").unlink()
        (wd / ".hills_checkpoint").unlink()
        assert h.run(wd) == 0
    h.build(edited(h, lambda raw: change(raw, factor=2), name="done"))
    capsys.readouterr()
    assert h.run(wd) == 0
    out = capsys.readouterr().out
    assert "extending prod.tpr" in out and "HILLS may not match" not in out
