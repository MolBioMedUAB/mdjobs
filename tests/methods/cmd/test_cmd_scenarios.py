"""The `cmd` method end to end: legacy GAMD=0 (setup, 07, gate)."""

import pytest
from helpers import Harness

from mdjobs.core import jobdir, registry


@pytest.fixture
def h(tmp_path, monkeypatch):
    monkeypatch.delenv("MOCK_RELAX_NS", raising=False)
    return Harness(tmp_path, registry.get("cmd"), monkeypatch)


def test_full_flow_stops_after_the_gate(h):
    wd = h.build(h.write_job({"long.enabled": False}))  # the legacy gamd_pipeline with GAMD=0
    assert h.run(wd) == 0
    assert h.mock_calls()[-1] == "07_Prod_002"
    assert not (wd / "inputs" / "09_GaMD_Equil.in").exists()
    progress = registry.get("cmd").progress(wd)
    assert progress.finished and (progress.done, progress.total) == (4, 4)


def test_gate_failure_exits_3(h, monkeypatch):
    monkeypatch.setenv("MOCK_RELAX_NS", "80")
    wd = h.build(h.write_job({"md.prod_ns": 100, "md.seg_ns": 25, "gate.window_ns": 50}))
    assert h.run(wd) == 3


def test_monte_carlo_barostat_is_allowed_with_a_warning(h):
    p = h.write_job({"md.barostat": "mc"})
    issues = jobdir.core_issues(h.load(p))
    assert [(i.severity, i.code) for i in issues] == [("warn", "mc-barostat")]
    wd = h.build(p)
    assert "barostat=2," in (wd / "inputs" / "07_Prod.in").read_text()


def test_a_gamd_block_is_an_unknown_key(h):
    from mdjobs.core.errors import ConfigError

    with pytest.raises(ConfigError, match="unknown key 'gamd'"):
        h.load(h.write_job({"gamd.mode": "dual"}))
