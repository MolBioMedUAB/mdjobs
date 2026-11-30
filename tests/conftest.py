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
        "MOCK_SIGNAL_PARENT",
        "MOCK_PARTIAL_GRO",
        "MOCK_GROMPP_NET_CHARGE",
        "MOCK_GROMPP_WARN",
        "MOCK_GMX_NO_PLUMED",
        "MOCK_GMX_GLIBCXX",
        "LIBSEARCH",
        "SLURM_CPUS_PER_TASK",
        "OMP_NUM_THREADS",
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
