import json
import os
import socket

import pytest

from mdjobs.core import state


def test_atomic_write_leaves_the_old_file_if_replace_fails(tmp_path, monkeypatch):
    p = tmp_path / "s.json"
    state.atomic_write_text(p, "old")

    def boom(a, b):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        state.atomic_write_text(p, "new")
    assert p.read_text() == "old"
    assert [f.name for f in tmp_path.iterdir()] == ["s.json"], "no temp file is left behind"


def test_state_roundtrip_and_stages(tmp_path):
    s = state.StateHandle(tmp_path / "state.json")
    s.mark_running(job="j")
    s.set_stage("min", "done", rc=0)
    s.set_verdict("gate", "stop", "fp1", "msg", 3)
    s.finish("stopped", 3)
    t = state.StateHandle(tmp_path / "state.json")
    assert t.data["status"] == "stopped" and t.data["last_exit"] == 3 and "pid" not in t.data
    assert t.stage("min")["status"] == "done" and t.verdict("gate")["fingerprint"] == "fp1"
    t.clear_verdict("gate")
    assert t.verdict("gate") is None


def test_corrupt_state_starts_fresh(tmp_path):
    p = tmp_path / "state.json"
    p.write_text("{not json")
    assert state.StateHandle(p).data["status"] == "new"
    p.write_text(json.dumps({"version": 99}))
    assert state.StateHandle(p).data["status"] == "new"


def test_is_job_active(tmp_path):
    p = tmp_path / "state.json"
    assert state.is_job_active(p) == (False, "")
    p.write_text(json.dumps({"status": "queued"}))
    assert state.is_job_active(p)[0]
    p.write_text(json.dumps({"status": "running", "host": socket.gethostname(), "pid": os.getpid()}))
    assert state.is_job_active(p)[0]
    p.write_text(json.dumps({"status": "running", "host": socket.gethostname(), "pid": 2**22 + 12345}))
    active, why = state.is_job_active(p)
    assert not active and "stale" in why
    p.write_text(json.dumps({"status": "running", "host": "other-host", "pid": 1}))
    assert state.is_job_active(p)[0]
    p.write_text(json.dumps({"status": "finished"}))
    assert not state.is_job_active(p)[0]
