"""identity.json, the input manifest and the refusal logic (CLAUDE.md §6).

identity.json = {method, method_version, fields, sha256}. `fields` and the files to hash come from MethodPlugin.identity():
    {"fields": {...}, "files": [absolute paths]}
A rerun whose identity differs exits 2 unless --allow-config-change is given. Lengths, gate/sanity settings and SLURM resources
are not identity; the plugin simply does not list them.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .state import atomic_write_text

IDENTITY_FILE = "identity.json"
MANIFEST_FILE = "inputs/MANIFEST.sha256"


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def compute_identity(plugin: Any, job: Any) -> dict[str, Any]:
    spec = plugin.identity(job)
    if not isinstance(spec, dict) or "fields" not in spec:
        raise ConfigError(f"method '{plugin.name}': identity() must return {{'fields': {{...}}, 'files': [...]}}")
    files = {}
    for f in spec.get("files", []):
        p = Path(f)
        if not p.is_file():
            raise ConfigError(
                f"identity file {p} does not exist (method '{plugin.name}'); check the paths in the job file"
            )
        files[str(p)] = sha256_file(p)
    fields = json.loads(json.dumps(spec["fields"], sort_keys=True, default=str))  # JSON-normalised
    return {
        "method": plugin.name,
        "method_version": plugin.version,
        "fields": fields,
        "sha256": dict(sorted(files.items())),
    }


def write_identity(workdir: Path, ident: dict[str, Any]) -> None:
    atomic_write_text(workdir / IDENTITY_FILE, json.dumps(ident, indent=2, sort_keys=True) + "\n")


def read_identity(workdir: Path) -> dict[str, Any] | None:
    p = workdir / IDENTITY_FILE
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text())
    except ValueError as e:
        raise ConfigError(f"{p} is not valid JSON ({e}); restore it or rebuild with --force") from e


def diff_identity(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Human-readable differences (the method version is informational and not compared)."""
    out = []
    if old.get("method") != new.get("method"):
        out.append(f"method: {old.get('method')!r} -> {new.get('method')!r}")
    of, nf = old.get("fields", {}), new.get("fields", {})
    for k in sorted(set(of) | set(nf)):
        if of.get(k) != nf.get(k):
            out.append(f"{k}: {of.get(k)!r} -> {nf.get(k)!r}")
    osha, nsha = old.get("sha256", {}), new.get("sha256", {})
    for k in sorted(set(osha) | set(nsha)):
        if osha.get(k) != nsha.get(k):
            what = "changed" if k in osha and k in nsha else ("added" if k in nsha else "removed")
            out.append(f"sha256 of {k}: {what}")
    return out


def refusal_message(diffs: list[str], where: str) -> str:
    return (
        f"{where}: the job identity changed since it was built:\n  - "
        + "\n  - ".join(diffs)
        + "\nResuming with a different identity would mix incompatible results. Restore the old values, use a new workdir, "
        "or override on purpose with --allow-config-change (mdjobs run) / --force (mdjobs build, which first moves "
        "the old run to .replaced/run-N/)."
    )


# ------------------------------------------------------------------------------------------------ input manifest
def write_manifest(workdir: Path, entries: dict[str, str]) -> None:
    """sha256sum format, so `cd <workdir> && sha256sum -c inputs/MANIFEST.sha256` works."""
    lines = [f"{h}  {rel}\n" for rel, h in sorted(entries.items())]
    atomic_write_text(workdir / MANIFEST_FILE, "".join(lines))


def read_manifest(workdir: Path) -> dict[str, str]:
    p = workdir / MANIFEST_FILE
    out: dict[str, str] = {}
    if p.is_file():
        for line in p.read_text().splitlines():
            if line.strip():
                h, rel = line.split("  ", 1)
                out[rel] = h
    return out


def hand_edited(workdir: Path) -> list[str]:
    """Files whose sha256 differs from the one recorded at build time (or that vanished)."""
    out = []
    for rel, h in read_manifest(workdir).items():
        p = workdir / rel
        if not p.is_file() or sha256_file(p) != h:
            out.append(rel)
    return out
