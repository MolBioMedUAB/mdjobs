"""`mdjobs clone JOB.yaml --replica 2-3`: copies of a job file with another replica number, comments kept."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from .config import read_yaml
from .errors import ConfigError


def parse_replicas(spec: str) -> list[int]:
    """'2', '2-4' or '2,5,7'."""
    out: list[int] = []
    for part in spec.split(","):
        m = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", part)
        if not m:
            raise ConfigError(f"--replica '{spec}': give a number, a range 2-4 or a list 2,5")
        first, last = int(m.group(1)), int(m.group(2) or m.group(1))
        if last < first:
            raise ConfigError(f"--replica '{part}': the range is empty")
        out += range(first, last + 1)
    return list(dict.fromkeys(out))


def _with_suffix(name: str, old: int, new: int) -> str:
    stem = re.sub(rf"_rep{old}$", "", name)
    return f"{stem}_rep{new}"


def clone_text(text: str, old: int, new: int, name: str) -> str:
    if re.search(r"(?m)^replica:[ \t]*\d+", text):
        text = re.sub(r"(?m)^(replica:[ \t]*)\d+", rf"\g<1>{new}", text, count=1)
    else:
        text = text.rstrip("\n") + f"\nreplica: {new}\n"
    renamed = _with_suffix(name, old, new)
    return re.sub(r"(?m)^(name:[ \t]*)[^\s#]+", lambda m: m.group(1) + renamed, text, count=1)


def clone(path: Path, replicas: list[int]) -> list[Path]:
    raw, text = read_yaml(path)
    old = raw.get("replica", 1)
    name, workdir = raw.get("name"), raw.get("workdir")
    if not isinstance(name, str) or not isinstance(old, int):
        raise ConfigError(f"{path}: needs 'name:' and a whole number 'replica:' to be cloned")
    if "{replica}" not in str(workdir):
        raise ConfigError(f"{path}: put {{replica}} in 'workdir:', otherwise every clone would use the same directory")
    targets = [(r, path.with_name(_with_suffix(path.stem, old, r) + path.suffix)) for r in replicas]
    existing = [str(t) for _, t in targets if t.exists()]
    if existing:
        raise ConfigError(f"not overwriting existing file(s): {', '.join(existing)}")
    out = []
    for replica, target in targets:
        new_text = clone_text(text, old, replica, name)
        check = yaml.safe_load(new_text)
        if check.get("replica") != replica:
            raise ConfigError(f"{path}: cannot rewrite 'replica:' (write it on its own line at the start of a line)")
        target.write_text(new_text)
        out.append(target)
    return out
