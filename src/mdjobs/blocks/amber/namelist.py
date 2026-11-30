"""Reading and writing Amber &cntrl inputs (from gamd_pipeline/scripts/gamd_inputs.py) and the text tests of run_MD.sh."""

from __future__ import annotations

import re

from ...core.errors import ConfigError


def split_top(text: str) -> list[str]:
    """Split on commas that are not inside quotes."""
    out, current, quote = [], "", None
    for ch in text:
        if quote:
            current += ch
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            current += ch
        elif ch == ",":
            out.append(current)
            current = ""
        else:
            current += ch
    out.append(current)
    return [x.strip() for x in out if x.strip()]


def strip_comment(line: str) -> str:
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "!":
            return line[:i]
    return line


def read_cntrl(text: str, name: str = "input") -> tuple[dict[str, str], str]:
    """(&cntrl key -> value, everything after the namelist, e.g. &ewald)."""
    m = re.search(r"&cntrl(.*?)^\s*/\s*$", text, re.S | re.M | re.I)
    if not m:
        raise ConfigError(f"{name}: no &cntrl block")
    body = " ".join(strip_comment(line) for line in m.group(1).splitlines())
    kv = {}
    for item in split_top(body):
        if "=" not in item:
            raise ConfigError(f"{name}: cannot read the &cntrl item '{item}'")
        key, value = item.split("=", 1)
        kv[key.strip().lower()] = value.strip()
    return kv, text[m.end() :].lstrip("\n")


def format_input(title: str, kv: dict[str, str], tail: str) -> str:
    lines = [f" {title}", " &cntrl"] + [f"   {k}={v}," for k, v in kv.items()] + [" /"]
    return "\n".join(lines) + "\n" + (tail if tail.strip() else "")


# The driver's own tests of an input file (same patterns as the greps of run_MD.sh).
def is_md(text: str) -> bool:
    return "imin=0" in text


def is_npt(text: str) -> bool:
    return re.search(r"ntp=[123]", text) is not None


def has_restraint(text: str) -> bool:
    return re.search(r"(^|[ ,])ntr=1", text, re.M) is not None


def number(text: str, key: str, name: str = "input") -> float:
    m = re.search(rf"(^|[ ,]){key}=([0-9.]+)", text, re.M)
    if not m:
        raise ConfigError(f"{name}: no '{key}=' value")
    return float(m.group(2))


def sed_first(text: str, replacements: list[tuple[str, str]]) -> str:
    """Like `sed -E 's/a/b/; s/c/d/'`: each substitution replaces the first match of every line."""
    out = []
    for line in text.splitlines(keepends=True):
        for pattern, repl in replacements:
            line = re.sub(pattern, repl, line, count=1)
        out.append(line)
    return "".join(out)
