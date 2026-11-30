import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))  # `import helpers`
sys.path.insert(0, str(Path(__file__).parent / "conformance"))  # `import checks`

from mdjobs.core import registry  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in (
        "MDJOBS_MACHINE",
        "MDJOBS_MACHINES",
        "MDJOBS_PHASE",
        "MOCK_LOG",
        "MOCK_FAIL_LABEL",
        "MOCK_KILL_PARENT",
        "MOCK_WALLTIME_UNITS",
        "MOCK_REJECT_VARIANTS",
        "MOCK_FAIL_STAGE",
        "MOCK_BLOWUP_STAGE",
        "MOCK_RELAX_NS",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(Path(os.environ.get("TMPDIR", "/tmp")) / "mdjobs-test-home-does-not-exist"))
    yield


@pytest.fixture
def registry_state():
    """Run a test that registers extra methods, then forget them."""
    yield registry
    registry.reset()


def all_method_names() -> list[str]:
    return registry.names(include_private=True)
