"""Driver parity (CLAUDE.md §9.2): legacy opes_pipeline/run_opes_gmx.sh and `mdjobs run` on the same job with the same mock gmx.

Compared: the gmx argument sequence (the port reads its inputs from inputs/, and -maxh depends on the clock and the budget, so
both are normalised), every filled mdp, plumed.dat and molinfo_helix.pdb (of the run and of the variant probe),
plumed_variant.txt, and the files the mock engine writes from them (.gro, COLVAR, State.data, ...). The legacy scripts run
from a copy, so nothing is written into opes_pipeline/."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from helpers import REPO, Harness
from opes_system import write_legacy_source, write_system

from mdjobs.core import registry

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash to run the legacy driver")
MOCK = REPO / "tests" / "mocks" / "mock_gmx.py"
LEGACY = REPO / "opes_pipeline"
THREADS = "6"

SHORT_LEGACY = {
    "EM1_STEPS": "20",
    "EM2_STEPS": "20",
    "HEAT_PS": "1",
    "DENS_PS": "1",
    "CA_PS": "1",
    "EQUIL_NS": "0.004",
    "UNB_NS": "0.004",
    "PROD_NS": "0.008",
    "SAVE_PS": "1",
    "SEED": "100001",  # the port's default seed: replica*100000 + 1
}
SHORT_JOB = {
    "stages": {
        "em1_steps": 20,
        "em2_steps": 20,
        "heat_ps": 1,
        "dens_ps": 1,
        "ca_ps": 1,
        "equil_ns": 0.004,
        "unbiased_ns": 0.004,
    },
    "prod": {"ns": 0.008, "save_ps": 1},
}


def case(legacy=None, opes=None, job=None, mock=None, from_state=False):
    return {
        "legacy": legacy or {},
        "opes": {"cv1": {"residues": "172-198"}, "ee_residues": "172-198", "barrier_kj": 50.0, **(opes or {})},
        "job": job or {},
        "mock": mock or {},
        "from_state": from_state,
    }


CASES = {
    "full_1d": case(),
    "full_2d_monitors_windows": case(
        legacy={
            "FIRST": "172",
            "LAST": "180",
            "FIRST2": "185",
            "LAST2": "193",
            "MONITOR_RANGES": "172-198 176-189",
            "MONITOR_WINDOWS": "172-198",
            "BARRIER": "100",
            "T": "300",
        },
        opes={
            "cv1": {"residues": "172-180"},
            "cv2": {"residues": "185-193"},
            "monitor_ranges": ["172-198", "176-189"],
            "monitor_windows": "172-198",
            "barrier_kj": 100.0,
        },
        job={"md": {"temp_k": 300.0}},
    ),
    "no_unbiased_run": case(legacy={"UNB_NS": "0"}, job={"stages": {"unbiased_ns": 0}}),
    "variant_fallback_net_charge": case(
        mock={"MOCK_REJECT_VARIANTS": "HA1 helix.lessthan,HA1 helix", "MOCK_GROMPP_NET_CHARGE": "1"}
    ),
    "from_state_1d": case(
        legacy={"PREPROD": "0", "START": "unbiased", "MAXH": "8000", "BARRIER": "100", "SEED": "200001"},
        opes={"barrier_kj": 100.0},
        job={"replica": 2, "start": {"mode": "from_state", "from_dir": "source", "prefix": "unbiased"}},
        from_state=True,
    ),
    "from_state_2d_ha2": case(
        legacy={
            "PREPROD": "0",
            "MAXH": "8000",
            "BARRIER": "100",
            "SEED": "200001",
            "FIRST": "172",
            "LAST": "180",
            "FIRST2": "185",
            "LAST2": "198",
        },
        opes={"cv1": {"residues": "172-180"}, "cv2": {"residues": "185-198"}, "barrier_kj": 100.0},
        job={"replica": 2, "start": {"mode": "from_state", "from_dir": "source", "prefix": "unbiased"}},
        from_state=True,
    ),
}


def normalised(argv: list[str]) -> list[str]:
    out, previous = [], ""
    for arg in argv:
        if previous == "-maxh":
            arg = "<maxh>"
        elif arg.startswith("inputs/"):
            arg = arg[len("inputs/") :]
        elif arg.startswith("/"):
            arg = Path(arg).name
        out.append(arg)
        previous = arg
    return out


def calls(log: Path) -> list[list[str]]:
    return [normalised(json.loads(x)["argv"]) for x in log.read_text().splitlines()] if log.exists() else []


def merged(base: dict, extra: dict) -> dict:
    out = json.loads(json.dumps(base))
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merged(out[key], value)
        else:
            out[key] = value
    return out


def run_legacy(tmp: Path, c: dict, source: Path | None) -> tuple[int, Path, list, str]:
    run = tmp / "legacy_run"
    if source is not None:  # what setup_helix_cv_run.sh copies into a new replica folder
        run.mkdir()
        for name in ("alox5.top", "alox5.gro", "alox5.ndx", "unbiased.gro", "unbiased.cpt", "plumed_variant.txt"):
            shutil.copy2(source / name, run / name)
        shutil.copytree(source / "mdp", run / "mdp")
    else:  # what run_opes_gmx.slurm copies into the run folder
        write_system(run)
        shutil.copytree(LEGACY / "mdp", run / "mdp")
    for name in ("run_opes_gmx.sh", "make_plumed.py"):
        shutil.copy2(LEGACY / name, run / name)
    bin_dir = tmp / "bin"  # make_plumed.py runs as `python3`: the test's interpreter
    bin_dir.mkdir()
    (bin_dir / "python3").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    (bin_dir / "python3").chmod(0o755)
    log = tmp / "legacy_calls.log"
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "PYTHONDONTWRITEBYTECODE": "1",
        "MDJOBS_PHASE": "run",
        "MPIRUN": sys.executable,
        "GMX": str(MOCK),
        "SLURM_CPUS_PER_TASK": THREADS,
        "MOCK_LOG": str(log),
        **c["mock"],
        **SHORT_LEGACY,
        **c["legacy"],
    }
    done = subprocess.run(["bash", "run_opes_gmx.sh"], cwd=run, env=env, capture_output=True, text=True, check=False)
    return done.returncode, run, calls(log), done.stdout + done.stderr


def write_port_job(directory: Path, c: dict) -> Path:
    write_system(directory)
    raw = {
        "schema": 1,
        "name": "opes_parity",
        "method": "opes",
        "replica": 1,
        "workdir": "{home}/jobs/parity/rep{replica}",
        "system": {"top": "alox5.top", "gro": "alox5.gro", "ndx": "alox5.ndx"},
        "opes": c["opes"],
    }
    raw = merged(merged(raw, SHORT_JOB), c["job"])
    path = directory / "job.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    return path


SKIPPED = (
    "commands.log",
    "state.json",
    "identity.json",
    "job.yaml",
    "job.resolved.yaml",
    "gmx_version.txt",
    "submit.sbatch",
)


def results(run: Path) -> dict[str, bytes]:
    """Files the engine and make_plumed write (logs, tprs and the inputs of either driver left out)."""
    out = {}
    for p in sorted(run.rglob("*")):
        rel = p.relative_to(run).as_posix()
        if not p.is_file() or rel.startswith(("inputs/", "mdp/", ".")) or rel in SKIPPED:
            continue
        if rel.startswith("alox5.") or rel.endswith((".log", ".tpr", ".mdp", ".py", ".sh")) or "/log_" in rel:
            continue
        out[rel] = p.read_bytes()
    return out


@pytest.mark.parametrize("name", list(CASES))
def test_same_inputs_and_engine_calls_as_the_legacy_driver(name, tmp_path, monkeypatch):
    c = CASES[name]
    (tmp_path / "port").mkdir()
    h = Harness(tmp_path / "port", registry.get("opes"), monkeypatch)
    job = write_port_job(tmp_path / "port" / "job", c)
    source = None
    if c["from_state"]:
        variant = "HA2 helix" if "ha2" in name else "HA1 helix.lessthan"
        source = write_legacy_source(job.parent / "source", variant, LEGACY / "mdp")
    rc_legacy, legacy_dir, legacy_calls, legacy_out = run_legacy(tmp_path, c, source)
    assert rc_legacy == 0, legacy_out[-3000:]

    monkeypatch.setenv("SLURM_CPUS_PER_TASK", THREADS)
    for key, value in c["mock"].items():
        monkeypatch.setenv(key, value)
    h.clear_mock_log()
    wd = h.build(job)
    assert h.run(wd) == 0

    assert calls(h.mock_log) == legacy_calls
    commands = [" ".join(argv[:2]) for argv in legacy_calls]
    if c["from_state"]:
        assert commands == ["grompp -f", "mdrun -s"]
        assert legacy_calls[0][legacy_calls[0].index("-c") + 1] == "unbiased.gro"
    else:
        preparation = 2 * 6 + (0 if c["legacy"].get("UNB_NS") == "0" else 2)
        rejected = [v for v in c["mock"].get("MOCK_REJECT_VARIANTS", "").split(",") if v]
        probes = 1 + len(rejected)
        assert len(legacy_calls) == preparation + probes + 2, commands
    legacy_mdp = {p.name: p.read_text() for p in legacy_dir.glob("*.mdp")}
    port_mdp = {p.name: p.read_text() for p in (wd / "inputs").glob("*.mdp")}
    assert legacy_mdp and port_mdp == legacy_mdp
    legacy_files, port_files = results(legacy_dir), results(wd)
    for key in ("plumed.dat", "molinfo_helix.pdb", "plumed_variant.txt"):
        assert key in legacy_files
    if not c["from_state"]:
        assert "ptest/plumed.dat" in legacy_files and "ptest/molinfo_helix.pdb" in legacy_files
    assert sorted(port_files) == sorted(legacy_files)
    for key, data in legacy_files.items():
        assert port_files[key] == data, key
