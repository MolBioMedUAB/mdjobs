"""OPES with system.type: membrane. The solution templates must stay byte-identical to the legacy ones; only the
pressure-coupling stages change for membrane."""

import pytest
from pydantic import ValidationError

from mdjobs.blocks.gromacs import mdp
from mdjobs.blocks.gromacs.config import GromacsSystem
from mdjobs.core.errors import ConfigError

NPT_STAGES = ("density", "calpha", "equil")
SAME_STAGES = ("em1", "em2", "heat", "unbiased", "prod")


def test_default_system_type_is_solution():
    system = GromacsSystem(top="a.top", gro="a.gro", ndx="a.ndx")
    assert system.type == "solution"


def test_unknown_system_type_is_refused():
    with pytest.raises(ValidationError):
        GromacsSystem(type="bilayer", top="a.top", gro="a.gro", ndx="a.ndx")


def test_templates_for_routes_by_type():
    assert mdp.templates_for("solution") == mdp.TEMPLATES
    assert mdp.templates_for("membrane") == mdp.TEMPLATES / "membrane"
    with pytest.raises(ConfigError):
        mdp.templates_for("other")


@pytest.mark.parametrize("stage", NPT_STAGES)
def test_membrane_npt_stages_are_semi_isotropic(stage: str):
    text = (mdp.TEMPLATES / "membrane" / f"{stage}.mdp").read_text()
    assert "pcoupltype              = semiisotropic" in text
    assert "ref-p                   = 1.0 1.0" in text
    assert "compressibility         = 4.5e-5 4.5e-5" in text


@pytest.mark.parametrize("stage", NPT_STAGES)
def test_solution_npt_stages_stay_isotropic(stage: str):
    text = (mdp.TEMPLATES / f"{stage}.mdp").read_text()
    assert "pcoupltype              = isotropic" in text


@pytest.mark.parametrize("stage", SAME_STAGES)
def test_other_stages_have_no_membrane_copy(stage: str):
    # only the NPT stages differ; the others come from the solution templates for both system types
    assert not (mdp.TEMPLATES / "membrane" / f"{stage}.mdp").exists()
