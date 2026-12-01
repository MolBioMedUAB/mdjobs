"""The whole of submit.sbatch for machines that use every part of it. The reference files were written by the earlier plain
Python builder, so they also show that the Jinja2 template changed nothing."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from mdjobs.core.errors import ConfigError
from mdjobs.core.machines import parse_machine
from mdjobs.core.slurm import sbatch

DATA = Path(__file__).parent / "data"
BASE = {"detect": {"hostname": ["x"]}, "scheduler": "slurm"}

CASES = {
    "gromacs_venv_scratch": (
        {
            "gromacs_plumed",
        },
        {},
        {
            "slurm": {"partition": "gpu", "gres": "gpu:a100:1", "cpus_per_task": 8, "time": "24:00:00"},
            "paths": {"home": "/h", "scratch": "$SCRATCH"},
            "python": {"modules": ["python/3.11"], "venv": "/envs/mdjobs"},
            "engines": {
                "gromacs": {
                    "modules": ["gcc/13", "gromacs/2026"],
                    "plumed": True,
                    "ld_library_path_prepend": ["/prod/gcc/lib64", "/prod/cuda lib"],
                    "env": {"PLUMED_KERNEL": "/p/libplumedKernel.so", "ODD": 'a "b" $(c) `d` $HOME'},
                }
            },
        },
    ),
    "amber_conda_no_gpu": (
        {"amber"},
        {"gpus": 0, "extra": ["--mem=4G"]},
        {
            "slurm": {"gres": "gpu:1", "extra": ["--signal=B:USR1@60"]},
            "paths": {"home": "/h", "scratch": "/scratch"},
            "python": {"conda": {"base": "/opt/conda", "env": "mdjobs"}},
            "engines": {"amber": {"amber_home": "/soft/amber"}},
        },
    ),
    "bare": ({"amber"}, {}, {"paths": {"home": "/h"}, "engines": {"amber": {}}}),
}


@pytest.mark.parametrize("name", CASES)
def test_script_is_unchanged(name):
    engines, own, entry = CASES[name]
    slurm = SimpleNamespace(**{"cpus_per_task": None, "gpus": None, "partition": None, "time": None, "extra": []} | own)
    job = SimpleNamespace(name="alox5_rep1", slurm=slurm)
    plugin = SimpleNamespace(name="some_method", engines=engines)
    text = sbatch.render(job, plugin, parse_machine("box", BASE | entry), "box", Path("/h/md/alox5/rep1"))
    assert text == (DATA / f"{name}.sbatch").read_text()


def test_a_missing_jinja2_is_explained(monkeypatch):
    monkeypatch.setitem(sys.modules, "jinja2", None)
    with pytest.raises(ConfigError, match="pip install jinja2"):
        sbatch._template()
