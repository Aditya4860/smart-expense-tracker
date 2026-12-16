"""The hourly job must run in exactly one Gunicorn worker per host."""
import sys
import types

import pytest

import app.core.scheduler as sched


@pytest.fixture
def fake_fcntl(monkeypatch, tmp_path):
    """Emulate POSIX flock semantics: one exclusive holder per lock path."""
    held = set()
    mod = types.ModuleType("fcntl")
    mod.LOCK_EX, mod.LOCK_NB = 2, 4

    def flock(fd, _flags):
        key = "the-lock"
        if key in held:
            raise BlockingIOError("locked")
        held.add(key)

    mod.flock = flock
    monkeypatch.setitem(sys.modules, "fcntl", mod)
    monkeypatch.setattr(sched, "_LEADER_LOCK_PATH", str(tmp_path / "sched.lock"))
    monkeypatch.setattr(sched, "_leader_lock_handle", None)
    yield held
    if sched._leader_lock_handle:
        sched._leader_lock_handle.close()
    sched._leader_lock_handle = None


def test_only_first_worker_becomes_leader(fake_fcntl, monkeypatch):
    assert sched._acquire_leader_lock() is True       # worker A leads
    assert sched._acquire_leader_lock() is True       # re-entrant in same process

    # Simulate worker B: a separate process has no handle of its own.
    leader_handle = sched._leader_lock_handle
    monkeypatch.setattr(sched, "_leader_lock_handle", None)
    assert sched._acquire_leader_lock() is False      # B must stand by
    sched._leader_lock_handle = leader_handle


def test_standby_worker_does_not_start_scheduler(fake_fcntl, monkeypatch):
    fake_fcntl.add("the-lock")                        # another worker already leads
    monkeypatch.setattr(sched, "_is_running", False)
    sched.start_scheduler()
    status = sched.get_scheduler_status()
    assert status["status"] == "standby"
    assert status["jobs"] == [] or status.get("total_jobs", 0) == 0


def test_scheduler_can_be_disabled(monkeypatch):
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setattr(sched, "_is_running", False)
    sched.start_scheduler()
    assert sched.get_scheduler_status()["status"] == "standby"
