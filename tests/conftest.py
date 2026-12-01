import json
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


@pytest.fixture
def slurm(tmp_path, monkeypatch):
    """Fake SLURM clients first on PATH; returns a function that reads or edits the fake queue."""
    bin_dir = tmp_path / "slurm_bin"
    bin_dir.mkdir()
    for program in ("sbatch", "squeue", "sacct"):
        wrapper = bin_dir / program
        wrapper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).resolve().parent}/mocks/fake_slurm.py" {program} "$@"\n'
        )
        wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_SLURM_DIR", str(tmp_path))

    def queue(set_state: str | None = None) -> list[dict]:
        path = tmp_path / "queue.json"
        jobs = json.loads(path.read_text()) if path.exists() else []
        if set_state:
            for job in jobs:
                job["state"] = set_state
            path.write_text(json.dumps(jobs))
        return jobs

    return queue


def all_method_names() -> list[str]:
    return registry.names(include_private=True)
