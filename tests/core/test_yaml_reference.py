"""docs/yaml_reference.md is the one the models and method cards generate."""

from helpers import REPO

from mdjobs.yaml_reference import render


def test_the_reference_is_up_to_date():
    assert (REPO / "docs" / "yaml_reference.md").read_text() == render(), "run: mdjobs dev yaml-reference"


def test_every_method_and_key_with_a_default_has_provenance():
    text = render()
    for method in ("cmd", "gamd", "opes"):
        assert f"## method: {method} " in text
    assert "| `md.temp_k` | number | `310.0` | agent proposal — unconfirmed |" in text
