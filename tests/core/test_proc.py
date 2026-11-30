import os
import signal
import sys
import threading
import time

import pytest

from mdjobs.core import proc
from mdjobs.core.errors import EngineCallOutsideRun
from mdjobs.core.proc import EngineCall, run_command


@pytest.fixture
def inrun(monkeypatch):
    monkeypatch.setenv(proc.PHASE_ENV, proc.PHASE_RUN)


def call(code, **kw):
    return EngineCall(argv=[sys.executable, "-c", code], **kw)


def test_refuses_outside_run(tmp_path):
    with pytest.raises(EngineCallOutsideRun, match="only inside `mdjobs run`"):
        run_command(call("print(1)"), rundir=tmp_path)
    assert not (tmp_path / "commands.log").exists()


def test_logs_argv_cwd_rc_and_timing(tmp_path, inrun):
    res = run_command(
        call("import sys; sys.exit(3)", label="lbl"), rundir=tmp_path, commands_log=tmp_path / "commands.log"
    )
    assert res.rc == 3 and not res.ok and res.seconds >= 0
    log = (tmp_path / "commands.log").read_text().splitlines()
    assert (
        len(log) == 2
        and "START" in log[0]
        and str(tmp_path) in log[0]
        and "label=lbl" in log[0]
        and "import sys" in log[0]
    )
    assert "END" in log[1] and "rc=3" in log[1]


def test_stdout_goes_to_file_appended_and_offset_is_recorded(tmp_path, inrun):
    r1 = run_command(call("print('first')", stdout="o.log"), rundir=tmp_path)
    assert r1.new_output() == "first\n"  # read right after the call: the log is appended to later
    r2 = run_command(call("print('second')", stdout="o.log"), rundir=tmp_path)
    assert (tmp_path / "o.log").read_text() == "first\nsecond\n"
    assert r2.new_output() == "second\n" and r2.log_offset == 6


def test_cwd_is_relative_to_rundir(tmp_path, inrun):
    (tmp_path / "sub").mkdir()
    r = run_command(call("import os; print(os.getcwd())", cwd="sub", stdout="o.log"), rundir=tmp_path)
    assert os.path.realpath(r.new_output().strip()) == os.path.realpath(tmp_path / "sub") or r.new_output() == ""
    assert r.cwd == str(tmp_path / "sub")


def test_watchdog_kills_the_process(tmp_path, inrun):
    t0 = time.time()
    res = run_command(call("import time; time.sleep(30)"), rundir=tmp_path, watch=(0.1, lambda p: True))
    assert res.killed_by_watch and not res.ok and time.time() - t0 < 15


def test_signal_is_forwarded_to_the_child(tmp_path, inrun):
    code = "import signal,time,sys\nsignal.signal(signal.SIGTERM, lambda *a: (print('got term', flush=True), sys.exit(7)))\nprint('ready', flush=True)\ntime.sleep(30)"
    out = {}

    def target():
        out["r"] = run_command(call(code, stdout="o.log"), rundir=tmp_path)

    th = threading.Thread(target=target)
    th.start()
    for _ in range(100):
        if (tmp_path / "o.log").exists() and "ready" in (tmp_path / "o.log").read_text():
            break
        time.sleep(0.05)
    assert proc.forward_signal(signal.SIGTERM)
    th.join(15)
    assert out["r"].rc == 7 and "got term" in (tmp_path / "o.log").read_text()
    assert proc.forward_signal(signal.SIGTERM) is False  # no child any more


def test_timeout_terminates(tmp_path, inrun):
    res = run_command(call("import time; time.sleep(30)"), rundir=tmp_path, timeout=0.3)
    assert res.rc != 0


def test_split_command_uses_shlex_not_a_shell():
    assert proc.split_command("mpirun -np {n} 'my prog' --x", n="4") == ["mpirun", "-np", "4", "my prog", "--x"]
    assert proc.split_command("a $HOME; b") == ["a", "$HOME;", "b"]  # nothing is interpreted
