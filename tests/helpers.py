"""Shared test helpers: a Harness that builds and runs example jobs of any registered method on the mock engine."""

from __future__ import annotations

import copy
import fnmatch
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from mdjobs.core import jobdir, registry
from mdjobs.core.config import load_job
from mdjobs.core.runner import Hooks, Runner

REPO = Path(__file__).resolve().parents[1]
EXAMPLE_MACHINES = REPO / "examples" / "machines.example.yaml"
# submit.sbatch names the job directory, so it differs between two copies of the same job
VOLATILE = {"state.json", "commands.log", "identity.json", "job.resolved.yaml", "job.yaml", "submit.sbatch"}


class SimulatedKill(BaseException):
    """Raised from a runner hook to simulate a crash between stages (bypasses every `except Exception`)."""


def write_machines(tmp: Path) -> Path:
    d = yaml.safe_load(EXAMPLE_MACHINES.read_text())
    d["testbox"]["paths"]["home"] = str(tmp / "home")
    # an executable file, as on a real machine (`machine --check` tests that the path exists); exec keeps the process tree
    gmx = tmp / "bin" / "gmx"
    gmx.parent.mkdir(parents=True, exist_ok=True)
    gmx.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{REPO}/tests/mocks/mock_gmx.py" "$@"\n')
    gmx.chmod(0o755)
    d["testbox"]["engines"]["gromacs"]["gmx"] = str(gmx)
    p = tmp / "machines.yaml"
    p.write_text(yaml.safe_dump(d))
    return p


def set_dotted(d: dict, path: str, value) -> None:
    keys = path.split(".")
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    d[keys[-1]] = value


def get_dotted(d: dict, path: str):
    for k in path.split("."):
        d = d[k]
    return d


def method_dir(plugin) -> Path:
    mod = sys.modules[type(plugin).__module__.rsplit(".", 1)[0]]
    return Path(mod.__file__).parent


def snapshot(
    workdir: Path, *, include_volatile: bool = False, keep: tuple[str, ...] | list[str] = ()
) -> dict[str, bytes]:
    """{relative path: bytes}. Unless include_volatile, the runner's own files, inputs/ and .replaced/ are left out, and so
    are other logs and dot-files EXCEPT those matching `keep` (a method's outputs: e.g. NAME.gamd.log, .prod_done)."""
    out = {}
    for p in sorted(workdir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(workdir).as_posix()
        if not include_volatile:
            if rel in VOLATILE or rel.startswith(("inputs/", ".replaced/", ".mdjobs", ".build-")):
                continue
            if (rel.endswith(".log") or rel.startswith(".")) and not matches(rel, list(keep)):
                continue
        out[rel] = p.read_bytes()
    return out


def matches(rel: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(Path(rel).name, pat) for pat in patterns)


class Harness:
    """Copies a method's examples into tmp, applies dotted-key mutations, builds and runs jobs in-process or in a subprocess."""

    def __init__(self, tmp: Path, plugin, monkeypatch, example: str | None = None):
        self.tmp, self.plugin, self.mp = tmp, plugin, monkeypatch
        self.machines = write_machines(tmp)
        monkeypatch.setenv("MDJOBS_MACHINES", str(self.machines))
        monkeypatch.setenv("MDJOBS_MACHINE", "testbox")
        self.src_examples = method_dir(plugin) / "examples"
        hints = method_dir(plugin) / "conformance.yaml"
        self.hints = yaml.safe_load(hints.read_text()) if hints.exists() else {}
        self.example = (
            example or self.hints.get("example") or sorted(p.name for p in self.src_examples.glob("*.yaml"))[0]
        )
        self.count = 0
        self.mock_log = tmp / "mock.log"
        monkeypatch.setenv("MOCK_LOG", str(self.mock_log))

    def raw_example(self) -> dict:
        return yaml.safe_load((self.src_examples / self.example).read_text())

    def base_example(self) -> dict:
        """The example with the conformance.yaml `quick` reductions, so that a full mock run takes seconds."""
        raw = self.raw_example()
        for path, value in self.hints.get("quick", {}).items():
            set_dotted(raw, path, value)
        return raw

    def write_job(self, mutations: dict | None = None, tag: str | None = None) -> Path:
        """A copy of the example (and its data files) with dotted-key mutations; each call gets its own directory and workdir."""
        self.count += 1
        tag = tag or f"j{self.count}"
        d = self.tmp / tag
        shutil.copytree(self.src_examples, d, dirs_exist_ok=True)
        raw = self.base_example()
        raw["workdir"] = "{home}/jobs/" + tag + "/rep{replica}"
        for k, v in (mutations or {}).items():
            set_dotted(raw, k, v)
        p = d / self.example
        p.write_text(yaml.safe_dump(raw, sort_keys=False))
        return p

    def load(self, yaml_path: Path):
        return load_job(yaml_path)

    def snapshot(self, workdir: Path) -> dict[str, bytes]:
        """The result files of a run, including whatever the method's outputs() declares."""
        spec = self.plugin.outputs(jobdir.load_resolved(workdir).job)
        return snapshot(workdir, keep=spec.whitelist())

    def build(self, yaml_path: Path, force: bool = False) -> Path:
        loaded = self.load(yaml_path)
        issues = jobdir.core_issues(loaded)
        assert not jobdir.has_errors(issues), [str(i) for i in issues]
        jobdir.build_job(loaded, force=force)
        return loaded.job.workdir

    def run(
        self,
        workdir: Path,
        *,
        smoke: bool = False,
        allow: bool = False,
        hooks: Hooks | None = None,
        env: dict | None = None,
    ) -> int:
        old = {}
        for k, v in (env or {}).items():
            old[k] = os.environ.get(k)
            os.environ[k] = v
        try:
            return Runner(workdir, smoke=smoke, allow_config_change=allow, hooks=hooks, install_signals=False).run()
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def run_subprocess(
        self, workdir: Path, env: dict | None = None, extra: list[str] | None = None
    ) -> subprocess.CompletedProcess:
        e = dict(os.environ)
        e["PYTHONPATH"] = str(REPO / "src")
        e.update(env or {})
        return subprocess.run(
            [sys.executable, "-m", "mdjobs", "run", str(workdir)] + (extra or []), env=e, capture_output=True, text=True
        )

    def mock_calls(self) -> list[str]:
        import json

        if not self.mock_log.exists():
            return []
        return [json.loads(line)["label"] for line in self.mock_log.read_text().splitlines()]

    def clear_mock_log(self) -> None:
        if self.mock_log.exists():
            self.mock_log.unlink()


def mutated(raw: dict, path: str, value) -> dict:
    r = copy.deepcopy(raw)
    set_dotted(r, path, value)
    return r


def reset_registry() -> None:
    registry.reset()
