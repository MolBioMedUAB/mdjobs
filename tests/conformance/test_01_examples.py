import checks
import pytest
from conftest import all_method_names
from helpers import Harness

from mdjobs.core import registry


@pytest.mark.parametrize("method", all_method_names())
def test_examples_validate(method, tmp_path, monkeypatch):
    checks.check_examples_validate(Harness(tmp_path, registry.get(method), monkeypatch))
