"""Two copies of the plugin running the scheduler election at the same time in ONE process.

Dispatcharr runs plugin discovery outside its own lock and executes the module afresh on every
pass, so two threads can construct the plugin at the same moment. Measured on 2026-12-17 in /data/logs: PID 331
logged "Plugin initialized" twice in the same millisecond, then "gave up after 8 attempts" from one
copy and "Scheduler lock acquired" from the other. Every guard in the module is a module global, so
the copies do not share it, and the records on disk carry only a PID, which the copies do share.

When the copies meet at the second record (a user's log, 2026-12-15), the copy that gives up also
removes the first record its sibling holds, because that record names the same PID.
"""
import importlib.util
import os
import sys
import threading

import pytest

import iptv_checker.plugin as pm
from tests.test_storage_rollout import rollout  # noqa: F401  (fixture)

TOKEN = "newboot:200"
STALE = "123\noldboot:100"


@pytest.fixture
def second_module(monkeypatch):
    """A second copy of plugin.py, executed the way Dispatcharr's loader does it."""
    name = "iptv_checker.plugin_second_copy"
    spec = importlib.util.spec_from_file_location(name, pm.__file__)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    assert module.Plugin is not pm.Plugin
    assert module._scheduler_init_lock is not pm._scheduler_init_lock
    return module


@pytest.fixture
def copies(rollout, second_module, monkeypatch):  # noqa: F811
    """One Plugin from each copy, with stale owner records at both paths."""
    # Both copies compute the same paths in Dispatcharr; here the fixtures redirect only the first.
    monkeypatch.setattr(second_module, "PluginConfig", pm.PluginConfig)
    # os.kill(pid, 0) terminates the process on Windows, and every PID here is this live process.
    monkeypatch.setattr(pm.os, "kill", lambda pid, sig: None)
    for module in (pm, second_module):
        monkeypatch.setattr(module, "_container_boot_token", lambda: TOKEN)
    records = pm._state_paths("SCHEDULER_LOCK_FILE")
    assert len(records) == 2, "the rollout keeps two owner records; this test needs both"
    for path in records:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(STALE)
    first = pm.Plugin.__new__(pm.Plugin)
    second = second_module.Plugin.__new__(second_module.Plugin)
    return first, second, records


def _pause_first_at_guard(first, nth):
    """Make the first copy stop while it holds the reclaim guard of the nth record."""
    holding, release = threading.Event(), threading.Event()
    real_write = first._write_lock_fd
    calls = []

    def write(fd, pid, token):
        real_write(fd, pid, token)
        calls.append(pid)
        if len(calls) == nth:
            holding.set()
            release.wait(10)

    first._write_lock_fd = write
    return holding, release


def _owner(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().splitlines()
    except FileNotFoundError:
        return None


@pytest.mark.parametrize("nth", [1, 2], ids=["at the old record", "at the current record"])
def test_a_second_copy_does_not_contest_or_undo_its_siblings_election(copies, caplog, nth):
    first, second, records = copies
    holding, release = _pause_first_at_guard(first, nth)
    won = {}
    thread = threading.Thread(target=lambda: won.update(first=first._acquire_scheduler_lock()))
    thread.start()
    try:
        assert holding.wait(10), "the first copy never reached the guard, so nothing was contested"
        won["second"] = second._acquire_scheduler_lock()
    finally:
        release.set()
        thread.join(10)

    assert won == {"first": True, "second": False}
    for path in records:
        assert _owner(path) == [str(os.getpid()), TOKEN], f"{path} no longer names the winner"
    assert "gave up" not in caplog.text


def test_a_copy_loaded_after_the_election_still_takes_over(copies):
    """A plugin reload in the owner process: the new copy must win, or the reload stops the cron."""
    first, second, _records = copies
    assert first._acquire_scheduler_lock() is True
    assert second._acquire_scheduler_lock() is True


def test_an_election_that_raises_does_not_block_the_next_copy(copies, monkeypatch):
    first, second, _records = copies

    def broken(path):
        raise RuntimeError("election failed")

    monkeypatch.setattr(first, "_elect_scheduler_lock_at", broken, raising=False)
    with pytest.raises(RuntimeError):
        first._acquire_scheduler_lock()
    assert second._acquire_scheduler_lock() is True
