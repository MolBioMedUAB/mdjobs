"""Copies of a job file with another replica number, comments kept: `mdjobs clone JOB.yaml --replica 2-3` and
`mdjobs submit JOB.yaml --rep 3`."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import read_yaml
from .errors import ConfigError
from .jobdir import RESOLVED_FILE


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


def _source(path: Path) -> tuple[str, int, dict, str]:
    """(text, replica, mapping, name) of a job file that is to be copied."""
    raw, text = read_yaml(path)
    old, name = raw.get("replica", 1), raw.get("name")
    if not isinstance(name, str) or not isinstance(old, int):
        raise ConfigError(f"{path}: needs 'name:' and a whole number 'replica:' to be cloned")
    return text, old, raw, name


def _require_replica_workdir(path: Path, raw: dict) -> None:
    if "{replica}" not in str(raw.get("workdir")):
        raise ConfigError(f"{path}: put {{replica}} in 'workdir:', otherwise every clone would use the same directory")


def _target(path: Path, old: int, replica: int) -> Path:
    return path.with_name(_with_suffix(path.stem, old, replica) + path.suffix)


def _copy_text(path: Path, text: str, old: int, replica: int, name: str) -> str:
    new_text = clone_text(text, old, replica, name)
    try:
        check = yaml.safe_load(new_text)
    except yaml.YAMLError:
        check = None
    if not isinstance(check, dict) or check.get("replica") != replica:
        raise ConfigError(f"{path}: cannot rewrite 'replica:' (write it on its own line at the start of a line)")
    return new_text


def clone(path: Path, replicas: list[int]) -> list[Path]:
    text, old, raw, name = _source(path)
    _require_replica_workdir(path, raw)
    targets = [(r, _target(path, old, r)) for r in replicas]
    existing = [str(t) for _, t in targets if t.exists()]
    if existing:
        raise ConfigError(f"not overwriting existing file(s): {', '.join(existing)}")
    out = []
    for replica, target in targets:
        target.write_text(_copy_text(path, text, old, replica, name))
        out.append(target)
    return out


@dataclass
class ReplicaFile:
    path: Path  # the job file that stands for the requested replica
    text: str
    new: bool  # not on disk yet: write() creates it

    def write(self) -> None:
        try:
            with self.path.open("x") as fh:  # "x": never replaces a file
                fh.write(self.text)
        except OSError as e:
            raise ConfigError(f"cannot write {self.path}: {e}") from e


def replica_file(path: Path, replica: int) -> ReplicaFile:
    """The job file for `mdjobs submit JOB.yaml --rep N`; writes nothing. It is JOB.yaml itself when that already is replica N,
    else the copy `clone` would write: new, or already there with exactly that content. Another content is never replaced."""
    text, old, raw, name = _source(path)
    if replica == old:
        return ReplicaFile(path, text, new=False)
    _require_replica_workdir(path, raw)
    if (path.parent / RESOLVED_FILE).is_file():
        raise ConfigError(
            f"{path} is in a built job directory, which gets no other replica's files: use --rep with your original job file"
        )
    target = _target(path, old, replica)
    new_text = _copy_text(path, text, old, replica, name)
    if not target.exists():
        return ReplicaFile(target, new_text, new=True)
    try:
        current = target.read_text()
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"{target} exists and cannot be read ({e}); not overwriting it") from e
    if current != new_text:
        raise ConfigError(
            f"{target} exists and differs from the copy of {path.name} for replica {replica}; not overwriting it. "
            f"To submit it as it is: `mdjobs submit {target}`. To make it again from {path.name}: move it away first."
        )
    return ReplicaFile(target, current, new=False)
