import pytest
import yaml
from helpers import write_machines

from mdjobs.core.config import load_job
from mdjobs.core.errors import ConfigError

BASE = {
    "schema": 1,
    "name": "j1",
    "method": "_template",
    "replica": 2,
    "workdir": "{home}/w/rep{replica}",
    "system": {"input": "in.txt"},
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MDJOBS_MACHINES", str(write_machines(tmp_path)))
    monkeypatch.setenv("MDJOBS_MACHINE", "testbox")
    (tmp_path / "job").mkdir()
    (tmp_path / "job" / "in.txt").write_text("x")
    return tmp_path


def write(env, **over):
    d = {**BASE, **over}
    d = {k: v for k, v in d.items() if v is not None}
    p = env / "job" / "j.yaml"
    p.write_text(yaml.safe_dump(d))
    return p


def test_loads_and_resolves_paths_and_placeholders(env):
    lj = load_job(write(env))
    assert lj.job.workdir == env / "home" / "w" / "rep2"
    assert lj.job.system.input == env / "job" / "in.txt"  # relative to the YAML's directory
    assert lj.job.replica == 2 and lj.detected.name == "testbox" and lj.detected.rule == "$MDJOBS_MACHINE"


def test_protocol_is_an_alias_of_method(env):
    p = write(env, method=None, protocol="_template")
    assert load_job(p).plugin.name == "_template"
    with pytest.raises(ConfigError, match="not both"):
        write(env, protocol="_template")
        load_job(env / "job" / "j.yaml")


def test_unknown_keys_are_errors_with_their_path(env):
    with pytest.raises(ConfigError, match=r"unknown key 'toy.prod_nss'"):
        load_job(write(env, toy={"prod_nss": 3}))
    with pytest.raises(ConfigError, match="unknown key 'extra'"):
        load_job(write(env, extra=1))


def test_schema_must_be_1(env):
    with pytest.raises(ConfigError, match="schema"):
        load_job(write(env, schema=2))
    with pytest.raises(ConfigError, match="missing required key 'schema'"):
        load_job(write(env, schema=None))


def test_bad_name_and_values_are_reported(env):
    with pytest.raises(ConfigError, match="name"):
        load_job(write(env, name="bad name"))
    with pytest.raises(ConfigError, match="toy.steps_per_unit"):
        load_job(write(env, toy={"steps_per_unit": 0}))


def test_data_placeholder_without_data_area_names_the_key(env):
    with pytest.raises(ConfigError, match=r"\{data\}.*paths.data"):
        load_job(write(env, workdir="{data}/x"))


def test_unknown_method_lists_registered(env):
    with pytest.raises(ConfigError, match="unknown method 'zzz'"):
        load_job(write(env, method="zzz"))


def test_missing_method_and_non_mapping(env):
    with pytest.raises(ConfigError, match="missing 'method:'"):
        load_job(write(env, method=None))
    p = env / "job" / "j.yaml"
    p.write_text("- a\n- b\n")
    with pytest.raises(ConfigError, match="must be a YAML mapping"):
        load_job(p)
    p.write_text("a: [unclosed\n")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_job(p)


def test_braces_other_than_placeholders_are_untouched(env):
    lj = load_job(write(env, toy={"seed_label": "ok"}, workdir="{home}/a{b}/rep{replica}"))
    assert str(lj.job.workdir).endswith("a{b}/rep2")
