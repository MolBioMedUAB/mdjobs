"""The core side of `mdjobs submit --rep`: replica_file() and load_job() of a job file that is not written yet."""

import pytest
from helpers import Harness

from mdjobs.core import clone, registry
from mdjobs.core.config import load_job
from mdjobs.core.errors import ConfigError

JOB = 'schema: 1\nname: abc_rep1   # the name\nmethod: gamd\nreplica: 1  # seeds\nworkdir: "{home}/x/rep{replica}"\n'


def test_replica_file_plans_the_copy_and_writes_only_when_asked(tmp_path):
    source = tmp_path / "job_rep1.yaml"
    source.write_text(JOB)
    same = clone.replica_file(source, 1)
    assert (same.path, same.text, same.new) == (source, JOB, False)

    planned = clone.replica_file(source, 2)
    assert planned.path == tmp_path / "job_rep2.yaml" and planned.new and not planned.path.exists()
    assert "name: abc_rep2   # the name" in planned.text and "replica: 2  # seeds" in planned.text
    planned.write()
    assert planned.path.read_text() == planned.text
    with pytest.raises(ConfigError, match="cannot write"):
        planned.write()

    again = clone.replica_file(source, 2)
    assert not again.new and again.text == planned.text
    planned.path.write_text("mine\n")
    with pytest.raises(ConfigError, match="not overwriting"):
        clone.replica_file(source, 2)
    assert planned.path.read_text() == "mine\n"


def test_replica_file_refuses_a_shared_workdir_and_a_job_directory(tmp_path):
    shared = tmp_path / "shared.yaml"
    shared.write_text("schema: 1\nname: x\nworkdir: /tmp/x\n")
    with pytest.raises(ConfigError, match=r"\{replica\}"):
        clone.replica_file(shared, 2)
    built = tmp_path / "wd"
    built.mkdir()
    (built / "job.yaml").write_text(JOB)
    (built / "job.resolved.yaml").write_text("{}\n")
    with pytest.raises(ConfigError, match="your original job file"):
        clone.replica_file(built / "job.yaml", 2)
    assert sorted(p.name for p in tmp_path.rglob("*.yaml")) == ["job.resolved.yaml", "job.yaml", "shared.yaml"]


def test_load_job_from_text_needs_no_file(tmp_path, monkeypatch):
    h = Harness(tmp_path, registry.get("_template"), monkeypatch)
    source = h.write_job(tag="txt")
    planned = clone.replica_file(source, 4)
    loaded = load_job(planned.path, text=planned.text)
    assert loaded.job.replica == 4 and loaded.job.workdir.name == "rep4"
    assert loaded.yaml_path == planned.path.resolve() and loaded.yaml_text == planned.text
    assert not planned.path.exists()
