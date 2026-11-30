"""CLAUDE.md rule 1: nothing in gamd_pipeline/, md_pipeline/ or opes_pipeline/ is modified, moved, deleted or littered with
generated files (e.g. __pycache__ from importing a legacy helper)."""

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
LEGACY = ["gamd_pipeline", "md_pipeline", "opes_pipeline"]


@pytest.mark.skipif(shutil.which("git") is None or not (REPO / ".git").exists(), reason="needs a git checkout")
def test_legacy_folders_are_unchanged_and_clean():
    out = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--"] + LEGACY,
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "", f"legacy folders differ from the committed state:\n{out.stdout}"


def test_no_bytecode_or_stray_files_in_the_legacy_folders():
    for d in LEGACY:
        assert not list((REPO / d).rglob("__pycache__")), f"__pycache__ in {d}"
        assert not list((REPO / d).rglob("*.pyc"))
