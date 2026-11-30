import socket

import pytest
import yaml

from mdjobs.core import machines as m
from mdjobs.core.errors import ConfigError

HOST = socket.gethostname()


def mfile(tmp_path, d, name="machines.yaml"):
    p = tmp_path / name
    p.write_text(yaml.safe_dump(d))
    return p


def entry(**kw):
    e = {"detect": {"hostname": ["^never-matches$"]}, "scheduler": "slurm", "paths": {"home": "/h"}}
    e.update(kw)
    return e


def test_explicit_machine_wins(tmp_path, monkeypatch):
    p = mfile(tmp_path, {"a": entry(), "b": entry()})
    monkeypatch.setenv("MDJOBS_MACHINE", "a")
    assert m.detect_machine(p, "b").name == "b" and m.detect_machine(p, "b").rule == "--machine"
    assert m.detect_machine(p).rule == "$MDJOBS_MACHINE"


def test_detect_rule_hostname_regex(tmp_path):
    p = mfile(tmp_path, {"a": entry(), "b": entry(detect={"hostname": ["^never$", "^" + HOST[:3]]})})
    d = m.detect_machine(p)
    assert d.name == "b" and "matched" in d.rule


def test_first_matching_entry_wins(tmp_path):
    p = mfile(tmp_path, {"x": entry(detect={"hostname": [".*"]}), "y": entry(detect={"hostname": [".*"]})})
    assert m.detect_machine(p).name == "x"


def test_rules_are_anded(tmp_path, monkeypatch):
    det = {"hostname": [".*"], "env_present": ["MDJOBS_TEST_VAR"], "path_exists": [str(tmp_path)]}
    p = mfile(tmp_path, {"a": entry(detect=det)})
    with pytest.raises(ConfigError, match="no machine"):
        m.detect_machine(p)
    monkeypatch.setenv("MDJOBS_TEST_VAR", "1")
    assert m.detect_machine(p).name == "a"
    det["path_exists"] = [str(tmp_path / "missing")]
    with pytest.raises(ConfigError):
        m.detect_machine(mfile(tmp_path, {"a": entry(detect=det)}, "m2.yaml"))


def test_no_match_error_shows_hostname_and_machines(tmp_path):
    with pytest.raises(ConfigError) as e:
        m.detect_machine(mfile(tmp_path, {"alpha": entry(), "beta": entry()}))
    assert HOST in str(e.value) and "alpha, beta" in str(e.value) and "--machine" in str(e.value)


def test_empty_detect_block_matches_nothing(tmp_path):
    with pytest.raises(ConfigError):
        m.detect_machine(mfile(tmp_path, {"a": entry(detect={})}))


def test_file_lookup_order(tmp_path, monkeypatch):
    explicit = mfile(tmp_path, {"e": entry()}, "explicit.yaml")
    viaenv = mfile(tmp_path, {"v": entry()}, "env.yaml")
    monkeypatch.setenv("MDJOBS_MACHINES", str(viaenv))
    assert m.find_machines_file(explicit) == explicit
    assert m.find_machines_file() == viaenv
    monkeypatch.delenv("MDJOBS_MACHINES")
    monkeypatch.setattr(m, "REPO_ROOT", tmp_path / "repo")
    (tmp_path / "repo").mkdir()
    mfile(tmp_path / "repo", {"r": entry()})
    assert m.find_machines_file() == tmp_path / "repo" / "machines.yaml"
    (tmp_path / "repo" / "machines.yaml").unlink()
    with pytest.raises(ConfigError, match="no machines.yaml found"):
        m.find_machines_file()
    home = tmp_path / "h"
    (home / ".config" / "mdjobs").mkdir(parents=True)
    mfile(home / ".config" / "mdjobs", {"u": entry()})
    monkeypatch.setenv("HOME", str(home))
    assert m.find_machines_file() == home / ".config" / "mdjobs" / "machines.yaml"


def test_missing_required_key_names_machine_and_key(tmp_path):
    bad = {"detect": {"hostname": ["^x$"]}, "scheduler": "slurm", "paths": {}}
    with pytest.raises(ConfigError, match=r"machine 'broken': missing key 'paths.home'"):
        m.detect_machine(mfile(tmp_path, {"broken": bad}), "broken")
    with pytest.raises(ConfigError, match="unknown key 'engines.gromacs.plumd'"):
        m.parse_machine("g", entry(engines={"gromacs": {"plumd": True}}))
    with pytest.raises(ConfigError, match="'scheduler'"):
        m.parse_machine("g", entry(scheduler="pbs"))


def test_capabilities_are_derived_from_engines():
    assert m.parse_machine("a", entry()).capabilities() == set()
    c = m.parse_machine(
        "a", entry(engines={"amber": {}, "gromacs": {"plumed": True}, "cpptraj": {"path": "/x"}, "mock": {"cmd": "x"}})
    )
    assert c.capabilities() == {"amber", "gromacs", "gromacs_plumed", "cpptraj", "mock"}
    assert m.parse_machine("a", entry(engines={"gromacs": {}})).capabilities() == {"gromacs"}


def test_placeholders():
    mc = m.parse_machine("a", entry(paths={"home": "/h", "data": "/d"}))
    vals = m.placeholder_values("a", mc, 3)
    assert m.substitute_placeholders({"p": "{home}/x/rep{replica}", "l": ["{data}"]}, vals, "a") == {
        "p": "/h/x/rep3",
        "l": ["/d"],
    }
    with pytest.raises(ConfigError, match=r"\{scratch\}.*'p'.*paths.scratch"):
        m.substitute_placeholders({"p": "{scratch}/x"}, vals, "a")


def test_env_vars_in_paths_are_expanded_or_flagged(tmp_path, monkeypatch):
    monkeypatch.delenv("DATA_TEST_VAR", raising=False)
    mc = m.parse_machine("a", entry(paths={"home": str(tmp_path), "data": "$DATA_TEST_VAR"}))
    res = {k: (s, d) for s, k, d in m.check_machine("a", mc)}
    assert res["paths.home"][0] == "ok" and res["paths.data"][0] == "unverified"
    monkeypatch.setenv("DATA_TEST_VAR", str(tmp_path))
    assert {k: s for s, k, d in m.check_machine("a", mc)}["paths.data"] == "ok"


def test_check_reports_missing_paths_and_does_not_run_engines(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("engine call")))
    mc = m.parse_machine(
        "a", entry(paths={"home": str(tmp_path)}, engines={"gromacs": {"gmx": "/no/such/gmx", "modules": ["x/1"]}})
    )
    res = {k: s for s, k, d in m.check_machine("a", mc)}
    assert res["engines.gromacs.gmx"] == "MISSING" and res["engines.gromacs.modules"] == "unverified"
