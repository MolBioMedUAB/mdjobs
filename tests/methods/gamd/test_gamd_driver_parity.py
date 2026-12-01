"""Driver parity (CLAUDE.md §9.2): legacy gamd_pipeline/run_MD.sh and `mdjobs run` on the same job with the same mock engine.

Every generated NAME.mdin and the GaMD inputs must be byte-identical, and the engine argument sequence the same (absolute paths
compared by file name). The legacy scripts run from a copy, so nothing is written into gamd_pipeline/."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import REPO, Harness

from mdjobs.core import registry

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash to run the legacy driver")
MOCK = REPO / "tests" / "mocks" / "mock_pmemd.py"
SHORT = {"PROD_NS": "4", "SEG_NS": "2", "DENS_CHUNKS": "2", "GATE_WINDOW_NS": "4", "GAMD_PROD_NS": "4"}


def case(system="solution", method="gamd", legacy=None, job=None, mock=None, smoke=False):
    return {
        "system": system,
        "method": method,
        "legacy": {**SHORT, **(legacy or {})},
        "job": job or {},
        "mock": mock or {},
        "smoke": smoke,
    }


CASES = {
    "solution": case(),
    "membrane": case(system="membrane"),
    "cmd_replica3_mc": case(
        method="cmd",
        legacy={"GAMD": "0", "REP": "3", "BAROSTAT": "mc"},
        job={"replica": 3, "md.barostat": "mc", "long.enabled": False},  # 08_Long: tests/methods/cmd/test_cmd_long.py
    ),
    "uneven_segments_npt": case(
        legacy={"PROD_NS": "5", "GAMD_PROD_NS": "3", "GAMD_ENSEMBLE": "npt"},
        job={"md.prod_ns": 5, "gamd.prod_ns": 3, "gamd.ensemble": "npt"},
    ),
    "gate_fail": case(
        legacy={"PROD_NS": "100", "SEG_NS": "25", "GATE_WINDOW_NS": "50"},
        job={"md.prod_ns": 100, "md.seg_ns": 25, "gate.window_ns": 50},
        mock={"MOCK_RELAX_NS": "80"},
    ),
    "gate_extension": case(
        legacy={
            "PROD_NS": "100",
            "SEG_NS": "25",
            "GATE_WINDOW_NS": "50",
            "GATE_EXTEND_NS": "100",
            "GAMD_PROD_NS": "25",
        },
        job={"md.prod_ns": 100, "md.seg_ns": 25, "gate.window_ns": 50, "gate.extend_ns": 100, "gamd.prod_ns": 25},
        mock={"MOCK_RELAX_NS": "80"},
    ),
    "box_restart": case(
        mock={
            "MOCK_BOX_STAGE": "05_Back",
            "MOCK_BOX_TIMES": "2",
            "MOCK_BOX_DELAY": "1.1",
        }  # bash 3.2 compares whole seconds
    ),
    "smoke_solution": case(smoke=True),
    "smoke_membrane": case(system="membrane", smoke=True),
}


def argv_key(argv):
    return [Path(x).name if x.startswith("/") else x for x in argv]


def calls(log: Path) -> list[list[str]]:
    return [argv_key(json.loads(x)["argv"]) for x in log.read_text().splitlines()] if log.exists() else []


def run_legacy(tmp: Path, c: dict, model: Path) -> tuple[int, Path, list, str]:
    shutil.copytree(REPO / "gamd_pipeline", tmp / "legacy_pipeline")
    rep = tmp / "legacy_run"
    rep.mkdir()
    log = tmp / "legacy_calls.log"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
        "MDJOBS_PHASE": "run",
        "SYSTEM": c["system"],
        "MODEL_PRMTOP": str(model / "example.parm7"),
        "MODEL_INPCRD": str(model / "example.rst7"),
        "PROT_RES": "1-6",
        "HET_RES": "7-8",
        "PMEMD_CPU": f"{sys.executable} {MOCK} --device cpu",
        "PMEMD_GPU": f"{sys.executable} {MOCK} --device gpu",
        "CPPTRAJ": "/nonexistent",
        "PYTHON": sys.executable,
        "MOCK_LOG": str(log),
        "WATCH_SEC": "3600",
        **c["mock"],
        **c["legacy"],
    }
    if c["smoke"]:
        env["DRY_RUN"] = "1"
    done = subprocess.run(
        ["bash", str(tmp / "legacy_pipeline" / "run_MD.sh")],
        cwd=rep,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, rep / "dryrun" if c["smoke"] else rep, calls(log), done.stderr


@pytest.mark.parametrize("name", list(CASES))
def test_same_inputs_and_engine_calls_as_the_legacy_driver(name, tmp_path, monkeypatch):
    c = CASES[name]
    for knob in ("MOCK_FAIL_STAGE", "MOCK_BLOWUP_STAGE", "MOCK_RELAX_NS"):
        monkeypatch.delenv(knob, raising=False)
    (tmp_path / "port").mkdir()
    h = Harness(tmp_path / "port", registry.get(c["method"]), monkeypatch, example=f"{c['method']}_{c['system']}.yaml")
    job = h.write_job({"sanity.watch_s": 3600, **c["job"]}, tag="job")
    rc_legacy, legacy_dir, legacy_calls, legacy_err = run_legacy(tmp_path, c, job.parent)
    h.clear_mock_log()
    for key, value in c["mock"].items():
        monkeypatch.setenv(key, value)
    wd = h.build(job)
    rc = h.run(wd, smoke=c["smoke"])
    port_dir = wd / "dryrun" if c["smoke"] else wd
    assert rc == rc_legacy, legacy_err[-2000:]
    legacy_mdin = {p.name: p.read_text() for p in legacy_dir.glob("*.mdin")}
    port_mdin = {p.name: p.read_text() for p in port_dir.glob("*.mdin")}
    assert legacy_mdin and sorted(port_mdin) == sorted(legacy_mdin)
    for stage, text in legacy_mdin.items():
        assert port_mdin[stage] == text, stage
    if not c["smoke"]:  # in a smoke run the legacy driver edits inputs/; the port reduces the mdin only
        for generated in ("09_GaMD_Equil.in", "10_GaMD_Prod.in"):
            if (legacy_dir / "inputs" / generated).exists():
                assert (port_dir / "inputs" / generated).read_text() == (legacy_dir / "inputs" / generated).read_text()
    assert calls(h.mock_log) == legacy_calls
