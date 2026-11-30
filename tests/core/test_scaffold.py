"""`mdjobs dev new-method`: every --kind yields a method that passes the generic conformance checks."""

import checks
import pytest
from helpers import Harness

from mdjobs.core import registry
from mdjobs.core.errors import ConfigError
from mdjobs.scaffold import KINDS, process_markers, scaffold


def test_marker_processing():
    text = "a\n# kind-begin: x\nb\n# kind-end: x\nc  # kind:y\nd  # kind:x\n| row | |  <!-- kind:y -->\n"
    assert process_markers(text, {"x"}) == "a\nb\nd\n"
    assert process_markers(text, {"y"}) == "a\nc\n| row | |\n"
    assert process_markers(text, set()) == "a\n"


def test_argument_validation(tmp_path):
    with pytest.raises(ConfigError, match="lowercase"):
        scaffold("Bad", "mock", "all", tmp_path)
    with pytest.raises(ConfigError, match="lowercase"):
        scaffold("_x", "mock", "all", tmp_path)
    with pytest.raises(ConfigError, match="--kind"):
        scaffold("ok", "mock", "weird", tmp_path)
    with pytest.raises(ConfigError, match="--engine"):
        scaffold("ok", "weird", "all", tmp_path)


def test_scaffold_does_not_touch_the_template_or_overwrite(tmp_path):
    scaffold("alpha_beta", "mock", "all", tmp_path)
    with pytest.raises(ConfigError, match="already exists"):
        scaffold("alpha_beta", "mock", "all", tmp_path)
    text = (tmp_path / "src/mdjobs/methods/alpha_beta/plugin.py").read_text()
    assert "class AlphaBetaPlugin" in text and 'name = "alpha_beta"' in text and 'config_key = "alpha_beta"' in text
    assert "_template" not in text and "kind-begin" not in text
    assert (tmp_path / "tests/methods/alpha_beta/test_alpha_beta_scenarios.py").exists()


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_kind_passes_conformance(kind, tmp_path, monkeypatch, registry_state):
    name = "m_" + kind.replace("-", "_")
    scaffold(name, "mock", kind, tmp_path)
    registry.discover(extra=[tmp_path / "src/mdjobs/methods"])
    plug = registry.get(name)
    (tmp_path / "work").mkdir()
    h = Harness(tmp_path / "work", plug, monkeypatch)
    checks.check_examples_validate(h)
    checks.check_build_deterministic(h)
    checks.check_full_run(h)
    checks.check_identity(h)
    checks.check_whitelist(h)
    checks.check_progress(h)
    checks.check_method_card(h)
    checks.check_no_engine_in_validate_build(h, monkeypatch)


def test_pruned_kinds_really_drop_stages(tmp_path, registry_state):
    for kind, expected in [
        ("engine", ["min", "equil"]),
        ("segmented", ["min", "equil", "prod"]),
        ("checkpointed", ["min", "equil", "long"]),
        ("probe", ["min", "equil", "probe"]),
        ("generate-check", ["min", "equil", "generate", "prod", "gate"]),
        ("all", ["min", "equil", "generate", "probe", "prod", "gate", "long"]),
    ]:
        name = "p_" + kind.replace("-", "_")
        scaffold(name, "mock", kind, tmp_path)
        registry.discover(extra=[tmp_path / "src/mdjobs/methods"])
        plug = registry.get(name)
        job = registry.job_model(name).model_validate(
            {
                "schema": 1,
                "name": "x",
                "method": name,
                "workdir": str(tmp_path / "w"),
                "system": {"input": str(tmp_path / "i")},
            }
        )
        assert [s.name for s in plug.stages(job)] == expected, kind
