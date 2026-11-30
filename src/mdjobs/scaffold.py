"""`mdjobs dev new-method`: copy methods/_template into methods/<name> and keep only the stage pattern asked for (--kind).

The template carries marker comments: `# kind-begin: X` ... `# kind-end: X` around blocks, `# kind:X` / `<!-- kind:X -->` at the end of
a line. Features: segmented, check, generate, probe, checkpointed. A feature that is not selected is removed; markers of the
selected ones are stripped.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from .core.errors import ConfigError
from .core.machines import REPO_ROOT

FEATURES = {"segmented", "check", "generate", "probe", "checkpointed"}
KINDS: dict[str, set[str]] = {
    "engine": set(),
    "segmented": {"segmented"},
    "checkpointed": {"checkpointed"},
    "generate-check": {"generate", "segmented", "check"},  # a gate extends a segmented stage, so it brings one
    "probe": {"probe"},
    "all": set(FEATURES),
}
ENGINES = ("mock", "amber", "gromacs", "gromacs_plumed")
FEATURE_FILES = {"templates/long.in": "checkpointed"}
TEXT_SUFFIXES = {".py", ".md", ".yaml", ".yml", ".in", ".txt"}
_BEGIN = re.compile(r"^\s*(?:#|<!--)\s*kind-begin:\s*(\w+)")
_END = re.compile(r"^\s*(?:#|<!--)\s*kind-end:\s*(\w+)")
_LINE = re.compile(r"\s*(?:#|<!--)\s*kind:(\w+)\s*(?:-->)?\s*$")


def process_markers(text: str, selected: set[str]) -> str:
    out, skipping = [], None
    for line in text.splitlines(keepends=True):
        b, e = _BEGIN.match(line), _END.match(line)
        if b:
            if b.group(1) not in selected:
                skipping = b.group(1)
            continue
        if e:
            if skipping == e.group(1):
                skipping = None
            continue
        if skipping:
            continue
        m = _LINE.search(line)
        if m:
            if m.group(1) not in selected:
                continue
            nl = "\n" if line.endswith("\n") else ""
            line = line[: m.start()].rstrip() + nl
        out.append(line)
    return "".join(out)


def camel(name: str) -> str:
    return "".join(p.capitalize() for p in name.split("_") if p)


def _rename(text: str, name: str, engine: str) -> str:
    text = text.replace("_template", name)
    text = re.sub(r"\bToy(Plugin|Config|Block|System)\b", lambda m: camel(name) + m.group(1), text)
    text = text.replace("toy_input", f"{name}_input").replace("toy_rep1", f"{name}_rep1")
    text = re.sub(r"\btoy\b", name, text)
    text = text.replace('engines = {"mock"}', f'engines = {{"{engine}"}}')
    return text


def scaffold(name: str, engine: str, kind: str, root: Path | None = None) -> list[Path]:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name.startswith("_"):
        raise ConfigError(f"method name '{name}': use lowercase letters, digits and '_', starting with a letter")
    if kind not in KINDS:
        raise ConfigError(f"unknown --kind '{kind}'; choose one of: {', '.join(KINDS)}")
    if engine not in ENGINES:
        raise ConfigError(f"unknown --engine '{engine}'; choose one of: {', '.join(ENGINES)}")
    root = Path(root) if root else REPO_ROOT
    src = Path(__file__).parent / "methods" / "_template"
    dest = root / "src" / "mdjobs" / "methods" / name
    if dest.exists():
        raise ConfigError(f"{dest} already exists; refusing to overwrite it")
    tdir = root / "tests" / "methods" / name
    stub = tdir / f"test_{name}_scenarios.py"
    if stub.exists():
        raise ConfigError(f"{stub} already exists; refusing to overwrite it (move it away or choose another name)")
    selected = KINDS[kind]
    written: list[Path] = []
    for f in sorted(src.rglob("*")):
        if not f.is_file() or "__pycache__" in f.parts:
            continue
        rel = f.relative_to(src)
        feat = FEATURE_FILES.get(rel.as_posix())
        if feat and feat not in selected:
            continue
        new_rel = Path(str(rel).replace("toy_input", f"{name}_input").replace("toy.yaml", f"{name}.yaml"))
        target = dest / new_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if f.suffix in TEXT_SUFFIXES:
            target.write_text(_rename(process_markers(f.read_text(), selected), name, engine))
        else:
            shutil.copyfile(f, target)
        written.append(target)
    tdir.mkdir(parents=True, exist_ok=True)
    stub.write_text(
        f'"""Scenarios of the {name} method (CLAUDE.md §3.5 step 5). The generic checks of tests/conformance run for it automatically.\n\n'
        f"Add: normal run, resume after each stage, wall-time stop, failure detection, golden files for generated inputs.\n"
        f'"""\nfrom mdjobs.core import registry\n\n\ndef test_{name}_is_registered():\n    assert "{name}" in registry.names()\n'
    )
    written.append(stub)
    return written
