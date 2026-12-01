"""The ported reweighting reproduces every golden case of the legacy gamd_reweight.py (numbers may differ by one unit in the
last printed digit, user decision 2026-11-30)."""

import importlib.util
import sys
from pathlib import Path

import pytest

from mdjobs.blocks.analysis import reweight

GOLD = Path(__file__).resolve().parents[2] / "golden"


@pytest.fixture(scope="module")
def cap():
    spec = importlib.util.spec_from_file_location("capture_golden_port", GOLD / "capture_golden.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["capture_golden_port"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_port_reproduces_every_golden_case(cap, monkeypatch):
    monkeypatch.setitem(cap.TOOLS, "gamd_reweight", Path(reweight.__file__))
    cases = [c for c in cap._cases() if c.tool == "gamd_reweight"]
    assert len(cases) >= 8
    problems = [m for c in cases for m in cap.compare(c, cap.run_case(c))]
    assert problems == []
