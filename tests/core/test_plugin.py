import pytest

from mdjobs.core import plugin, stages
from mdjobs.core.errors import ExitCode


def test_exit_code_values_are_the_documented_ones():
    assert [
        int(c) for c in (ExitCode.OK, ExitCode.ERROR, ExitCode.CONFIG_REFUSED, ExitCode.GATE_STOP, ExitCode.WALLTIME)
    ] == [0, 1, 2, 3, 4]


def test_stage_types_are_all_stages():
    assert len(stages.ALL_STAGE_TYPES) == 9
    for t in stages.ALL_STAGE_TYPES:
        assert issubclass(t, stages.Stage)
        assert hasattr(plugin, t.__name__), f"{t.__name__} is re-exported from core.plugin"


@pytest.mark.parametrize("cls", [stages.MultiWalkerStage, stages.ArrayStage, stages.DriverStage])
def test_reserved_stage_types_are_interfaces_only(cls):
    assert cls.reserved is True
    kwargs = {
        stages.MultiWalkerStage: dict(
            name="w", n_walkers=2, walker_dirs=lambda c: [], build_call=lambda c, r: None, marker=stages.Marker("x")
        ),
        stages.ArrayStage: dict(name="a", n_tasks=2, build_call=lambda c, i: None),
        stages.DriverStage: dict(name="d"),
    }[cls]
    st = cls(**kwargs)
    assert st.is_done(None) is False
    with pytest.raises(NotImplementedError, match="reserved|not designed"):
        st.run(None)


def test_runnable_stage_types_are_not_reserved():
    for t in (
        stages.EngineStage,
        stages.SegmentedStage,
        stages.CheckpointedStage,
        stages.GenerateStage,
        stages.CheckStage,
        stages.ProbeStage,
    ):
        assert t.reserved is False


def test_output_spec_whitelist_and_extra_keys():
    spec = plugin.OutputSpec(restart=["*.cpt"], results=["*.xtc", "*.cpt"])
    assert spec.whitelist() == ["*.cpt", "*.xtc"]
    with pytest.raises(ValueError):
        plugin.OutputSpec(bogus=1)


def test_issue_formatting():
    i = plugin.error("engine-missing", "no gmx", "engines.gromacs", "add it")
    assert str(i) == "[error] engine-missing: no gmx (at engines.gromacs) -- add it"


def test_progress_text():
    p = plugin.Progress(stage="prod", index=4, n_stages=7, done=2, total=6, unit="ns")
    assert p.text() == "prod (5/7)  2/6 ns"
    assert plugin.progress_from_status([("a", True), ("b", True)]).finished
    assert plugin.progress_from_status([("a", True), ("b", False)]).stage == "b"
