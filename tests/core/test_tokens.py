import pytest

from mdjobs.blocks.tokens import render_tokens
from mdjobs.core.errors import ConfigError


def test_plain_replacement_with_and_without_at_signs():
    assert render_tokens("a=@X@ b=@Y@", {"X": 1, "@Y@": "two"}) == "a=1 b=two"


def test_unresolved_token_is_a_hard_error_naming_it():
    with pytest.raises(ConfigError, match=r"07_Prod.in: unresolved tokens \['@NOPE@'\]"):
        render_tokens("x=@NOPE@ @OK@", {"OK": 1}, "07_Prod.in")


def test_email_like_text_is_not_a_token():
    assert render_tokens("user@example.org", {}) == "user@example.org"
