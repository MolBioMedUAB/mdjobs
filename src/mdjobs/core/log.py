"""Log lines with the legacy tags ([run ], [skip], [gate], [box ], [watch], [info], [warn], [dry ]) on stdout."""

from __future__ import annotations

import sys

TAGS = ("run ", "skip", "gate", "box ", "watch", "info", "warn", "dry ")


def emit(tag: str, msg: str) -> None:
    if tag not in TAGS:
        raise ValueError(f"unknown log tag {tag!r}")
    print(f"[{tag}] {msg}", flush=True)


def run(msg: str) -> None:
    emit("run ", msg)


def skip(msg: str) -> None:
    emit("skip", msg)


def gate(msg: str) -> None:
    emit("gate", msg)


def box(msg: str) -> None:
    emit("box ", msg)


def watch(msg: str) -> None:
    emit("watch", msg)


def info(msg: str) -> None:
    emit("info", msg)


def dry(msg: str) -> None:
    emit("dry ", msg)


def warn(msg: str) -> None:
    emit("warn", msg)


def error(msg: str) -> None:
    """Errors go to stderr, without a tag, as the legacy scripts did."""
    print(msg, file=sys.stderr, flush=True)
