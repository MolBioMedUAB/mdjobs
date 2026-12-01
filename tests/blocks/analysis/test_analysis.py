"""`mdjobs analyse` (M5): parity of the COLVAR tools with the legacy helpers, the cpptraj presets and frame extraction on mock
jobs, the legacy reweighting arguments through the CLI, and nice / detach."""

import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from helpers import REPO, Harness
from typer.testing import CliRunner

from mdjobs.blocks.analysis import blocks, frames, opes_weights, runtime
from mdjobs.cli import app
from mdjobs.core import registry

runner = CliRunner()
HELPERS = REPO / "opes_pipeline" / "helpers"
FIELDS_1D = "time helix.lessthan ee rg opes.bias opes.rct opes.zed opes.neff opes.nker"


def colvar(path: Path, fields: str = FIELDS_1D, n: int = 4000, step_ps: float = 20.0, seed: int = 3) -> Path:
    """A synthetic COLVAR: the CVs wander between 0 and 16."""
    rng = random.Random(seed)
    names = fields.split()
    lines = [f"#! FIELDS {fields}"]
    values = {name: 8.0 for name in names}
    for i in range(n):
        row = []
        for name in names:
            if name == "time":
                row.append(f"{i * step_ps:.6f}")
                continue
            if name.startswith("helix"):
                values[name] = min(16.0, max(0.0, values[name] + rng.uniform(-1.2, 1.2)))
                v = values[name]
            elif name == "opes.bias":
                v = rng.uniform(0, 30)
            elif name == "opes.rct":
                v = 20 + i / n
            else:
                v = rng.uniform(0.5, 100)
            row.append(f"{v:.6f}")
        lines.append(" " + " ".join(row))
    path.write_text("\n".join(lines) + "\n")
    return path


def test_colvar_output_is_the_legacy_one(tmp_path, monkeypatch, capsys):
    colvar(tmp_path / "COLVAR")
    args = ["COLVAR", "--barrier", "100", "--block-ns", "10", "--bins", "0:16:1"]
    legacy = subprocess.run(
        [sys.executable, str(HELPERS / "analyse_colvar.py"), *args],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    monkeypatch.chdir(tmp_path)
    opes_weights.main(args)
    assert capsys.readouterr().out == legacy.stdout


def test_colvar_second_cv_gives_a_surface(tmp_path, monkeypatch, capsys):
    colvar(tmp_path / "COLVAR", "time helix.lessthan helix2.lessthan ee opes.bias opes.rct")
    monkeypatch.chdir(tmp_path)
    r = runner.invoke(
        app, ["analyse", "opes", "colvar", "COLVAR", "--barrier", "100", "--cv2", "helix2.lessthan", "--bins", "0:16:4"]
    )
    assert r.exit_code == 0, r.output
    assert "2D surface of helix.lessthan and helix2.lessthan" in r.output and "CV1 bin  CV2 bin" in r.output
    bad = runner.invoke(app, ["analyse", "opes", "colvar", "COLVAR", "--barrier", "100", "--cv2", "nope"])
    assert bad.exit_code != 0 and "no column 'nope'" in str(bad.exception) + bad.output


@pytest.mark.skipif(shutil.which("bash") is None or shutil.which("awk") is None, reason="needs bash and awk")
@pytest.mark.parametrize(("block", "seed"), [("10", 1), ("7", 5)])
def test_blocks_output_is_the_legacy_one(tmp_path, capsys, block, seed):
    path = colvar(tmp_path / "COLVAR", seed=seed)
    legacy = subprocess.run(
        ["bash", str(HELPERS / "blk.sh"), str(path), block], capture_output=True, text=True, check=True
    )
    blocks.main([str(path), block])
    assert capsys.readouterr().out == legacy.stdout


def test_blocks_reads_the_columns_of_a_2d_colvar(tmp_path, capsys):
    path = colvar(
        tmp_path / "COLVAR", "time helix.lessthan helix2.lessthan ee rg opes.bias opes.rct opes.zed opes.neff opes.nker"
    )
    blocks.main([str(path), "20"])
    out = capsys.readouterr().out
    assert out.count("crossings(<7<->>13)=") == 4 and "rct=  20." in out


@pytest.mark.skipif(shutil.which("bash") is None or shutil.which("awk") is None, reason="needs bash and awk")
def test_frame_selection_is_the_legacy_one(tmp_path):
    colvar(tmp_path / "COLVAR", seed=11)
    env = {"PATH": "/usr/bin:/bin", "GMX": shutil.which("true"), "STRIDE_PS": "20", "MINSEP_PS": "3000"}
    subprocess.run(
        ["bash", str(HELPERS / "extract_cv_frames.sh"), "3 7 10 13", "2", "0.3"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    with open(tmp_path / "COLVAR") as fh:
        chosen = frames.select(frames.rows_of(fh), ["3", "7", "10", "13"], 2, 0.3, 20, 3000)
    assert "".join(f"{f.line()}\n" for f in chosen) == (tmp_path / "frames_cv" / "frames_list.txt").read_text()


# --------------------------------------------------------------------------------------------- on job directories
def test_frames_of_an_opes_job(tmp_path, monkeypatch):
    h = Harness(tmp_path, registry.get("opes"), monkeypatch)
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    h.clear_mock_log()
    args = [
        "analyse",
        "opes",
        "frames",
        str(wd),
        "--targets",
        "1",
        "--tol",
        "100",
        "--min-sep-ps",
        "0",
        "--stride-ps",
        "4",
    ]
    r = runner.invoke(app, args)
    assert r.exit_code == 0, r.output
    assert list((wd / "frames_cv").glob("cv1_t*.pdb")) and (wd / "frames_cv" / "solute.tpr").is_file()
    assert "groups Protein System" in next((wd / "frames_cv").glob("cv1_t*.pdb")).read_text()
    assert h.mock_calls()[0] == "convert-tpr"


def cmd_job(tmp_path, monkeypatch):
    h = Harness(tmp_path, registry.get("cmd"), monkeypatch)
    d = yaml.safe_load(h.machines.read_text())
    d["testbox"]["engines"]["cpptraj"] = {"path": "{python} {repo}/tests/mocks/mock_cpptraj.py"}
    h.machines.write_text(yaml.safe_dump(d))
    wd = h.build(h.write_job())
    assert h.run(wd) == 0
    return wd


def test_cpptraj_presets_use_the_job_masks(tmp_path, monkeypatch):
    wd = cmd_job(tmp_path, monkeypatch)
    r = runner.invoke(app, ["analyse", "cpptraj", "image", str(wd), "--print"])
    assert r.exit_code == 0, r.output
    assert "trajin 07_Prod_*.nc\ntrajin 08_Long_*.nc\nautoimage anchor :1-6@CA\n" in r.output
    assert not (wd / "image.nc").exists()
    for preset in ("image", "prot_rmsd", "strip_solvent", "solution_check"):
        r = runner.invoke(app, ["analyse", "cpptraj", preset, str(wd)])
        assert r.exit_code == 0, (preset, r.output)
    assert (wd / "dry.nc").read_text().count("strip !(:1-8)") == 1  # nsolute of the job
    r = runner.invoke(app, ["analyse", "cpptraj", "site_check", str(wd), "--site", "fe=:7@O,:8@FE"])
    assert (
        r.exit_code == 0
        and "distance fe :7@O :8@FE out site_distances.dat" in (wd / "analysis" / "site_check.cpptraj.in").read_text()
    )
    again = runner.invoke(app, ["analyse", "cpptraj", "image", str(wd)])
    assert again.exit_code == 2 and "not overwriting image.nc" in again.output
    assert "cpptraj image" in (wd / "commands.log").read_text()


# ------------------------------------------------------------------------------------------------------ CLI details
def test_reweighting_takes_the_legacy_arguments(tmp_path, monkeypatch):
    shutil.copytree(REPO / "tests" / "fixtures" / "legacy" / "gamd", tmp_path / "gamd")
    monkeypatch.chdir(tmp_path)
    r = runner.invoke(
        app,
        [
            "analyse",
            "gamd",
            "reweight-prep",
            "--logs",
            "gamd/10_GaMD_Prod_*.gamd.log",
            "--temp",
            "310",
            "--out",
            "w.dat",
        ],
    )
    assert r.exit_code == 0, r.output
    golden = REPO / "tests" / "golden" / "gamd_reweight" / "prep" / "files" / "weights.dat"
    assert (tmp_path / "w.dat").read_text().splitlines()[0].split()[1] == golden.read_text().splitlines()[0].split()[1]
    assert len((tmp_path / "w.dat").read_text().splitlines()) == len(golden.read_text().splitlines())


def test_nice_and_threads(monkeypatch):
    calls = []
    monkeypatch.setattr(os, "nice", lambda n: calls.append(n))
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    monkeypatch.setattr(runtime, "current_machine", lambda: None)
    assert runtime.prepare(["COLVAR", "--nice"], ["analyse", "opes", "blocks"]) == ["COLVAR"]
    assert calls == [19] and os.environ["OMP_NUM_THREADS"] == "1"
    os.environ.pop("OMP_NUM_THREADS")


def test_a_machine_can_ask_for_detached_analyses(monkeypatch, capsys):
    class Settings:
        nice, omp_threads, detach = 19, 1, True

    class Machine:
        analysis = Settings()

    spawned = []
    monkeypatch.setattr(runtime, "current_machine", lambda: Machine())
    monkeypatch.setattr(runtime, "spawn_self", lambda args, log: spawned.append((args, str(log))) or 42)
    monkeypatch.delenv("MDJOBS_DETACHED", raising=False)
    assert runtime.prepare(["COLVAR"], ["analyse", "opes", "blocks"]) is None
    assert spawned[0][0] == ["analyse", "opes", "blocks", "COLVAR"] and "pid 42" in capsys.readouterr().out
    monkeypatch.setattr(os, "nice", lambda n: None)
    assert runtime.prepare(["COLVAR", "--foreground"], ["analyse", "opes", "blocks"]) == ["COLVAR"]
    monkeypatch.setenv("MDJOBS_DETACHED", "1")  # the background process itself does not detach again
    assert runtime.prepare(["COLVAR"], ["analyse", "opes", "blocks"]) == ["COLVAR"]
    os.environ.pop("OMP_NUM_THREADS", None)


def test_a_half_written_last_line_is_skipped(tmp_path, capsys):
    path = colvar(tmp_path / "COLVAR", n=600)
    blocks.main([str(path), "10"])
    whole = capsys.readouterr().out
    path.write_text(path.read_text() + " 12000.000000 9.5")
    blocks.main([str(path), "10"])
    assert capsys.readouterr().out == whole
    with open(path) as fh:
        assert frames.rows_of([*fh, " 12020.000000"])[-1][0] == 12000.0


def test_help_and_print_are_never_detached(monkeypatch):
    class Settings:
        nice, omp_threads, detach = None, None, True

    class Machine:
        analysis = Settings()

    monkeypatch.setattr(runtime, "current_machine", lambda: Machine())
    monkeypatch.setattr(runtime, "spawn_self", lambda *a: pytest.fail("detached"))
    monkeypatch.delenv("MDJOBS_DETACHED", raising=False)
    for flag in ("--help", "--print"):
        assert runtime.prepare(["image", flag], ["analyse", "cpptraj"]) == ["image", flag]


def test_opes_weights_include_walls_and_refuse_moving_restraints(tmp_path, capsys):
    def colvar(name: str, extra: str) -> str:
        path = tmp_path / name
        rows = [f"{1000.0 * i} {i % 10} 0.0 0.0 {5.0 if i % 10 > 6 else 0.0}" for i in range(200)]
        path.write_text(f"#! FIELDS time d opes.bias opes.rct {extra}\n" + "\n".join(rows) + "\n")
        return str(path)

    args = ["--barrier", "40", "--bins", "0:10:1"]
    opes_weights.main([colvar("walls", "wall1.bias"), *args])
    with_wall = capsys.readouterr().out
    opes_weights.main([colvar("plain", "other"), *args])
    without = capsys.readouterr().out
    assert "static bias columns wall1.bias" in with_wall and "static bias" not in without
    assert with_wall.split("CV bin")[1] != without.split("CV bin")[1]
    with pytest.raises(SystemExit, match="moving restraint"):
        opes_weights.main([colvar("moving", "moving1.bias"), *args])


def test_the_max_frame_of_a_negative_cv():
    rows = [(20.0 * i, -2.5 + (1.0 if i == 3 else 0.0)) for i in range(10)]
    assert frames.select(rows, [], stride_ps=20)[-1].line() == "max 60 -1.500"
