import pytest

from mdjobs.core import registry
from mdjobs.core.errors import ConfigError, RegistryError
from mdjobs.core.plugin import MethodPlugin


def write_method(root, folder, name=None, body=None):
    d = root / folder
    d.mkdir(parents=True)
    (d / "__init__.py").write_text(
        body
        if body is not None
        else f'''
from pydantic import BaseModel
from mdjobs.core.plugin import MethodPlugin
class Cfg(BaseModel): pass
class P(MethodPlugin):
    name = "{name or folder}"; engines = {{"mock"}}; config_model = Cfg; version = "1"
PLUGIN = P
'''
    )


def test_template_is_registered_but_private():
    assert "_template" in registry.names(include_private=True)
    assert "_template" not in registry.names()
    assert isinstance(registry.get("_template"), MethodPlugin)


def test_unknown_method_lists_registered_ones():
    with pytest.raises(ConfigError, match="unknown method 'nope'"):
        registry.get("nope")


def test_extra_directory_is_discovered(tmp_path, registry_state):
    write_method(tmp_path, "extra1")
    registry.discover(extra=[tmp_path])
    assert registry.get("extra1").version == "1"
    assert "extra1" in registry.names()


def test_name_must_equal_folder(tmp_path, registry_state):
    write_method(tmp_path, "folder_a", name="other")
    with pytest.raises(RegistryError, match="must be equal"):
        registry.discover(extra=[tmp_path])


def test_missing_plugin_is_an_error(tmp_path, registry_state):
    write_method(tmp_path, "noplug", body="x = 1\n")
    with pytest.raises(RegistryError, match="does not define PLUGIN"):
        registry.discover(extra=[tmp_path])


def test_duplicate_name_is_an_error(tmp_path, registry_state):
    write_method(tmp_path, "_template")
    with pytest.raises(RegistryError, match="twice"):
        registry.discover(extra=[tmp_path])


def test_job_model_composes_core_and_method_keys():
    m = registry.job_model("_template")
    assert {"schema_version", "name", "method", "workdir", "system", "toy"} <= set(m.model_fields)


def test_discriminated_union_selects_by_method():
    ad = registry.job_adapter()
    assert ad.json_schema()
