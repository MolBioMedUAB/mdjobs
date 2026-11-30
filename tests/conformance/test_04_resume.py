import checks
import pytest
from conftest import all_method_names
from helpers import Harness

from mdjobs.core import registry


@pytest.mark.parametrize("method", all_method_names())
def test_kill_resume(method, tmp_path, monkeypatch):
    checks.check_kill_resume(Harness(tmp_path, registry.get(method), monkeypatch))
