from types import SimpleNamespace

import pytest

from mdjobs.core import identity as ident
from mdjobs.core.errors import ConfigError


class P:
    name, version = "m", "1"

    def identity(self, job):
        return {"fields": {"b": 2, "a": job.a}, "files": job.files}


def test_compute_is_canonical_and_hashes_files(tmp_path):
    f = tmp_path / "top.parm7"
    f.write_text("abc")
    i = ident.compute_identity(P(), SimpleNamespace(a=1, files=[str(f)]))
    assert i["fields"] == {"a": 1, "b": 2} and i["sha256"] == {str(f): ident.sha256_file(f)} and i["method"] == "m"
    assert ident.sha256_file(f) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_missing_identity_file_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="does not exist"):
        ident.compute_identity(P(), SimpleNamespace(a=1, files=[str(tmp_path / "nope")]))


def test_bad_identity_return_value():
    class Bad(P):
        def identity(self, job):
            return {"x": 1}

    with pytest.raises(ConfigError, match="identity\\(\\) must return"):
        ident.compute_identity(Bad(), SimpleNamespace())


def test_diff_and_refusal_message(tmp_path):
    f = tmp_path / "x"
    f.write_text("1")
    old = ident.compute_identity(P(), SimpleNamespace(a=1, files=[str(f)]))
    f.write_text("2")
    new = ident.compute_identity(P(), SimpleNamespace(a=5, files=[str(f)]))
    d = ident.diff_identity(old, new)
    assert any(x.startswith("a: 1 -> 5") for x in d) and any("changed" in x for x in d)
    assert ident.diff_identity(old, old) == []
    msg = ident.refusal_message(d, "/w")
    assert "--allow-config-change" in msg and "--force" in msg


def test_write_read_and_corrupt(tmp_path):
    assert ident.read_identity(tmp_path) is None
    ident.write_identity(tmp_path, {"a": 1})
    assert ident.read_identity(tmp_path) == {"a": 1}
    (tmp_path / "identity.json").write_text("{")
    with pytest.raises(ConfigError, match="not valid JSON"):
        ident.read_identity(tmp_path)


def test_manifest_is_sha256sum_format_and_detects_edits(tmp_path):
    (tmp_path / "inputs").mkdir()
    a = tmp_path / "inputs" / "a.in"
    a.write_text("one")
    ident.write_manifest(tmp_path, {"inputs/a.in": ident.sha256_file(a)})
    line = (tmp_path / "inputs" / "MANIFEST.sha256").read_text()
    assert line == f"{ident.sha256_file(a)}  inputs/a.in\n"
    assert ident.hand_edited(tmp_path) == []
    a.write_text("two")
    assert ident.hand_edited(tmp_path) == ["inputs/a.in"]
    a.unlink()
    assert ident.hand_edited(tmp_path) == ["inputs/a.in"]
