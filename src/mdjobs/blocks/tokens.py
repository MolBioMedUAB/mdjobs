"""@TOKEN@ template rendering shared by every engine (CLAUDE.md §3.6): plain replacement and a hard error on any
unresolved @[A-Z_]+@, exactly as the legacy renderers did."""

from __future__ import annotations

import re
from typing import Mapping

from ..core.errors import ConfigError

_UNRESOLVED = re.compile(r"@[A-Z_]+@")


def render_tokens(text: str, tokens: Mapping[str, str], name: str = "template") -> str:
    for key, value in tokens.items():
        text = text.replace(key if key.startswith("@") else f"@{key}@", str(value))
    left = _UNRESOLVED.findall(text)
    if left:
        raise ConfigError(f"{name}: unresolved tokens {sorted(set(left))}")
    return text
