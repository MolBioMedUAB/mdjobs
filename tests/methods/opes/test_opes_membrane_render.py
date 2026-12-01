"""render_all with the membrane folder: NPT stages come from it, every other stage falls back to the solution template."""

import pytest

from mdjobs.blocks.gromacs import mdp


@pytest.fixture
def rendered(tmp_path):
    solution = tmp_path / "solution"
    membrane = tmp_path / "membrane"
    mdp.render_all(mdp.templates_for("solution"), solution, mdp.Lengths())
    mdp.render_all(mdp.templates_for("membrane"), membrane, mdp.Lengths())
    return solution, membrane


def test_membrane_renders_every_stage(rendered):
    _, membrane = rendered
    assert sorted(p.stem for p in membrane.glob("*.mdp")) == sorted(mdp.STAGES)


@pytest.mark.parametrize("stage", ("em1", "em2", "heat", "unbiased", "prod"))
def test_non_npt_stages_equal_solution(rendered, stage):
    solution, membrane = rendered
    assert (membrane / f"{stage}.mdp").read_bytes() == (solution / f"{stage}.mdp").read_bytes()


@pytest.mark.parametrize("stage", ("density", "calpha", "equil"))
def test_npt_stages_are_semi_isotropic_only_for_membrane(rendered, stage):
    solution, membrane = rendered
    assert "semiisotropic" in (membrane / f"{stage}.mdp").read_text()
    assert "semiisotropic" not in (solution / f"{stage}.mdp").read_text()
