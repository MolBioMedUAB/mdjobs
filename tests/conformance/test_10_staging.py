import checks
import pytest
from conftest import all_method_names
from helpers import Harness

from mdjobs.core import registry


@pytest.mark.parametrize("method", all_method_names())
def test_staged_run_interrupted_and_resumed(method, tmp_path, monkeypatch):
    checks.check_staged(Harness(tmp_path, registry.get(method), monkeypatch), monkeypatch)
