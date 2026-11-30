"""The helix_alpharmsd preset against the golden outputs of opes_pipeline/make_plumed.py (tests/golden/make_plumed): byte for
byte, for every golden case that succeeded, plus the legacy error when the structure has no FE1 residue."""

import importlib.util
import sys
from pathlib import Path

import pytest

from mdjobs.blocks.gromacs.topology import protein_atom_count, read_gro
from mdjobs.blocks.plumed.presets import helix_alpharmsd
from mdjobs.core.errors import ConfigError

REPO = Path(__file__).resolve().parents[3]
GOLD = REPO / "tests" / "golden"
MINI_GRO = REPO / "tests" / "fixtures" / "legacy" / "mini.gro"


def _capture():
    spec = importlib.util.spec_from_file_location("capture_golden", GOLD / "capture_golden.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["capture_golden"] = mod
    spec.loader.exec_module(mod)
    return mod


CASES = {c.key: c for c in _capture()._cases() if c.tool == "make_plumed"}


def _ok(key: str) -> bool:
    return int((GOLD / key / "exit_code.txt").read_text()) == 0


def _range(text: str) -> tuple[int, int]:
    lo, hi = text.split("-")
    return int(lo), int(hi)


def spec_from_args(args: list[str]) -> helix_alpharmsd.HelixSpec:
    """The legacy make_plumed.py command line as a HelixSpec (argparse defaults where an option is absent)."""
    value = lambda flag, default: args[args.index(flag) + 1] if flag in args else default  # noqa: E731
    windows = value("--monitor-windows", "")
    return helix_alpharmsd.HelixSpec(
        first=int(value("--first", 172)),
        last=int(value("--last", 198)),
        first2=int(value("--first2", 0)),
        last2=int(value("--last2", 0)),
        monitor_ranges=tuple(_range(t) for t in value("--monitor-ranges", "").split()),
        monitor_windows=_range(windows) if windows else None,
        ee_first=int(value("--ee-first", 172)),
        ee_last=int(value("--ee-last", 198)),
        r0=float(value("--r0", 0.08)),
        temperature=float(value("--temperature", 310.0)),
        barrier=float(value("--barrier", 50.0)),
        pace=int(value("--pace", 500)),
        sigma_min=float(value("--sigma-min", 0.1)),
        colvar_stride=int(value("--colvar-stride", 500)),
        state_stride=int(value("--state-stride", 50000)),
        flush=int(value("--flush", 0)),
        gly=value("--gly", "HA1"),
        cvarg=value("--cvarg", "helix.lessthan"),
        restart="--restart" in args,
        monitor="--monitor" in args,
    )


SUCCESSFUL = sorted(k for k in CASES if _ok(k))


def test_every_successful_golden_case_is_covered():
    assert len(SUCCESSFUL) >= 11
    assert all("mini.gro" in CASES[k].args for k in SUCCESSFUL)


@pytest.mark.parametrize("key", SUCCESSFUL)
def test_helix_preset_matches_make_plumed(key):
    gro = read_gro(MINI_GRO)
    result = helix_alpharmsd.build(gro.atoms, protein_atom_count(gro, "FE1"), spec_from_args(CASES[key].args))
    out = GOLD / key / "files" / "out"
    assert result.plumed_dat.encode() == (out / "plumed.dat").read_bytes()
    assert result.molinfo_pdb.encode() == (out / helix_alpharmsd.MOLINFO_FILE).read_bytes()
    # make_plumed.py prints the CV residues on stderr
    stderr = (GOLD / key / "stderr.txt").read_text()
    assert f"CV residues: {result.cv_residues}" in stderr


@pytest.mark.parametrize("key", sorted(k for k in CASES if not _ok(k)))
def test_structure_without_the_end_residue_is_refused(key, tmp_path):
    gro_path = tmp_path / "nofe.gro"
    gro_path.write_text(MINI_GRO.read_text().replace("FE1", "XXX"))  # as capture_golden.py builds it
    with pytest.raises(ConfigError, match="no residue named FE1"):
        protein_atom_count(read_gro(gro_path), "FE1")
