"""Unit tests of the Amber blocks and adapter."""

import sys

import pytest
from pydantic import ValidationError

from mdjobs.blocks.amber import boost, namelist, render, sanity, topology
from mdjobs.blocks.amber.config import AmberSystem, MDConfig
from mdjobs.core import machines
from mdjobs.core.errors import ConfigError, MdjobsError
from mdjobs.engines import get_adapter
from mdjobs.engines.amber import AmberAdapter


def machine(**engines):
    return machines.parse_machine(
        "m", {"detect": {}, "scheduler": "slurm", "paths": {"home": "/h"}, "engines": engines}
    )


def adapter(**amber):
    return AmberAdapter(machine(amber=amber))


# ------------------------------------------------------------------------------------------ adapter
def test_adapter_is_registered_and_gives_the_amber_capability():
    m = machine(amber={"amber_home": "/opt/amber"})
    assert "amber" in m.capabilities() and isinstance(get_adapter("amber", m), AmberAdapter)


def test_engine_commands_come_from_amber_home_never_pmemd_mpi():
    a = adapter(amber_home="/opt/amber")
    assert a.command("cpu") == ["/opt/amber/bin/pmemd"] and a.command("gpu") == ["/opt/amber/bin/pmemd.cuda"]
    assert a.env() == {"AMBERHOME": "/opt/amber"}


def test_cpptraj_is_found_like_the_legacy_driver(tmp_path, monkeypatch):
    """machines.yaml, else PATH, else $AMBERHOME/bin (run_MD.sh: `command -v cpptraj || echo $AMBERHOME/bin/cpptraj`)."""

    def executable(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n")
        path.chmod(0o755)
        return str(path)

    in_home = executable(tmp_path / "amber" / "bin" / "cpptraj")
    on_path = executable(tmp_path / "path" / "cpptraj")
    a = adapter(amber_home=str(tmp_path / "amber"))
    monkeypatch.setenv("PATH", str(tmp_path / "path"))
    assert a.cpptraj_command() == [on_path]
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert a.cpptraj_command() == [in_home]
    assert adapter(amber_home=str(tmp_path / "none")).cpptraj_command() is None


def test_engine_commands_from_amberhome_set_by_a_module(monkeypatch):
    a = adapter(modules=["amber/24"])
    monkeypatch.setenv("AMBERHOME", "/mod/amber")
    assert a.command("gpu") == ["/mod/amber/bin/pmemd.cuda"]
    monkeypatch.delenv("AMBERHOME")
    assert a.command("gpu") == ["pmemd.cuda"] and a.env() == {}


def test_explicit_commands_are_split_after_expanding_variables(monkeypatch):
    monkeypatch.setenv("NPROC", "8")
    a = adapter(pmemd_cpu="mpirun -np $NPROC /x/pmemd.MPI", pmemd_gpu="/x/pmemd.cuda")
    assert a.command("cpu") == ["mpirun", "-np", "8", "/x/pmemd.MPI"] and a.command("gpu") == ["/x/pmemd.cuda"]


def test_available_names_the_missing_keys():
    assert adapter(amber_home="/x").available() == []
    assert adapter(pmemd_cpu="a", pmemd_gpu="b").available() == []
    issue = adapter(pmemd_gpu="b").available()[0]
    assert issue.code == "engine-incomplete" and "amber_home" in issue.hint
    assert AmberAdapter(machine()).available()[0].code == "engine-missing"


def test_preflight_fails_when_an_engine_is_not_there():
    with pytest.raises(MdjobsError, match="Amber CPU engine '/no/such/bin/pmemd' not found"):
        adapter(amber_home="/no/such").preflight(None)
    adapter(pmemd_cpu=sys.executable, pmemd_gpu=sys.executable).preflight(None)


def test_pmemd_argument_order_is_the_legacy_one():
    a = adapter(amber_home="/a")
    call = a.call(
        "pmemd",
        {
            "label": "n",
            "device": "gpu",
            "i": "n.mdin",
            "o": "n.out",
            "p": "m.parm7",
            "c": "s.rst7",
            "r": "n.rst7",
            "ref": "s.rst7",
            "x": "n.nc",
            "inf": "n.mdinfo",
        },
        None,
    )
    assert call.argv[1:] == [
        "-O",
        "-i",
        "n.mdin",
        "-o",
        "n.out",
        "-p",
        "m.parm7",
        "-c",
        "s.rst7",
        "-r",
        "n.rst7",
        "-ref",
        "s.rst7",
        "-x",
        "n.nc",
        "-inf",
        "n.mdinfo",
    ]
    assert call.stdout == "n.log" and call.label == "n"
    with pytest.raises(MdjobsError, match="no operation"):
        a.call("sander", {"label": "n"}, None)


# ------------------------------------------------------------------------------------------ config
def system(**kw):
    base = {"type": "solution", "prmtop": "a", "inpcrd": "b", "protein_residues": "1-6", "het_residues": "none"}
    return AmberSystem(**{**base, **kw})


@pytest.mark.parametrize("bad", [{"protein_residues": "1:6"}, {"het_residues": "7"}, {"type": "gas"}, {"nsolute": "x"}])
def test_system_values_are_checked(bad):
    with pytest.raises(ValidationError):
        system(**bad)


def test_defaults_are_the_legacy_ones():
    md = MDConfig()
    assert (
        md.temp_k,
        md.cut_a,
        md.barostat,
        md.traj_ps,
        md.prod_ns,
        md.seg_ns,
        md.dens_chunks,
        md.max_box_restarts,
    ) == (310.0, 10.0, "berendsen", 100, 250, 25, 5, 5)
    assert md.chunked_stages == ["Density"] and md.cpu_stages == [] and md.save_coords is True


@pytest.mark.parametrize("field", ["prod_ns", "seg_ns"])
def test_lengths_are_whole_nanoseconds(field):
    for bad in (2.5, 25.0, 0, "25"):
        with pytest.raises(ValidationError):
            MDConfig(**{field: bad})


# ------------------------------------------------------------------------------------------ files
def test_unreadable_topology_is_a_config_error(tmp_path):
    f = tmp_path / "x.parm7"
    f.write_text("not a topology\n")
    for path in (f, tmp_path / "missing"):
        with pytest.raises(ConfigError, match="not a readable Amber parm7"):
            topology.read_parm7(path)


def test_steps_follow_the_template_time_step(tmp_path):
    spec = render.RenderSpec("solution", "1-6", "none", 8, 310, 10, "berendsen", 7, 100)
    at2 = render.tokens(spec, 0.002)
    assert (at2["@NSTLIM_PROD@"], at2["@NTWX_PROD@"]) == ("3500000", "50000")
    at4 = render.tokens(spec, 0.004)
    assert (at4["@NSTLIM_PROD@"], at4["@NTWX_PROD@"]) == ("1750000", "25000")
    with pytest.raises(ConfigError, match="no Amber templates"):
        render.render_inputs(render.RenderSpec("gas", "1-6", "none", 8, 310, 10, "mc", 1, 1), tmp_path)


@pytest.mark.parametrize(
    ("prod_ns", "seg_ns", "ntave", "expected"),
    [
        (500, 25, 10000, (250000000, 12500000)),
        (50, 25, 10000, (25000000, 12500000)),
        (25, 25, 3000000, (15000000, 12000000)),  # both rounded to multiples of ntave
        (0.01, 25, 10000, (10000, 12500000)),
        (100, 1, 600000, (50400000, 600000)),  # a segment is never shorter than ntave
    ],
)
def test_gamd_segment_steps(prod_ns, seg_ns, ntave, expected):
    assert boost.segment_steps(prod_ns, seg_ns, 0.002, ntave) == expected


def test_prep_windows_must_be_shorter():
    like = (render.TEMPLATES / "solution" / "07_Prod.in").read_text()
    like = (
        like.replace("@NSTLIM_PROD@", "1")
        .replace("@NTWX_PROD@", "1")
        .replace("@TEMP@", "310.0")
        .replace("@CUT@", "10.0")
    )
    like = like.replace("@BAROSTAT@", " barostat=1, taup=1.0,")
    with pytest.raises(ConfigError, match="prep_aves"):
        boost.derive_gamd_inputs(like, 47, traj_ps=100, prep_aves=10)


def test_namelist_reader_keeps_quoted_commas_and_the_tail():
    kv, tail = namelist.read_cntrl(" t\n &cntrl\n  a=1, mask=':1,2', ! c=3\n  b=2,\n /\n &ewald\n  skinnb=3.0,\n /\n")
    assert kv == {"a": "1", "mask": "':1,2'", "b": "2"} and tail.startswith(" &ewald")
    with pytest.raises(ConfigError, match="no &cntrl"):
        namelist.read_cntrl("nothing")


def test_sed_first_replaces_the_first_match_of_every_line():
    assert namelist.sed_first("a=1 a=2\na=3\n", [(r"a=[0-9]+", "a=9")]) == "a=9 a=2\na=9\n"


# ------------------------------------------------------------------------------------------ sanity
def test_numerical_problem_ignores_the_mc_barostat_lines():
    assert sanity.numerical_problem(" EELEC =  NaN \n") and sanity.numerical_problem("vlimit exceeded for step 4\n")
    assert not sanity.numerical_problem(" MC Barostat: NaN \n") and not sanity.numerical_problem(" NaNo = 1\n")


def test_density_ignores_the_averages_block():
    text = " Density = 1.01\n Density = 1.05\n A V E R A G E S\n Density = 0.0\n"
    assert sanity.density_range(text) == (1.01, 1.05)
    assert sanity.check("n", text, True, 0.9, 1.2) == (None, "n: density over the run, min/max 1.01 1.05 g/cc")
    assert "left the window" in sanity.check("n", text, True, 1.02, 1.2)[0]
    assert sanity.check("n", text, False, 1.02, 1.2) == (None, None)
    assert "overflowed" in sanity.check("n", " VOLUME = ****\n", False, 0.9, 1.2)[0]


def test_a_nan_density_is_outside_the_window():
    assert "left the window" in sanity.check("n", " Density = 1.01\n Density = NaN\n", True, 0.9, 1.2)[0]


def test_amber_home_may_contain_variables(monkeypatch):
    monkeypatch.setenv("MDJ_SOFT", "/soft")
    a = adapter(amber_home="$MDJ_SOFT/amber24")
    assert a.command("gpu") == ["/soft/amber24/bin/pmemd.cuda"] and a.env() == {"AMBERHOME": "/soft/amber24"}


def test_overflow_ignores_header_and_step_count_lines() -> None:
    harmless = "| Initial total potential statistics: VmaxP = ********\n      A V E R A G E S   O V E R ******* S T E P S\n"
    assert sanity.overflow_lines(harmless) == []
    assert sanity.overflow_lines(harmless + " EPtot      = **************\n") == [(3, " EPtot      = **************")]
