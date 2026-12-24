"""A schedule saved after a start with no usable schedule must run without a restart.

One process owns the scheduler. Save Schedule can reach any worker, and a worker that is not the
owner only writes the reload flag, which only the owner's running loop reads. Before the fix the
owner started that loop only when a schedule was already saved, so nothing read the flag: the button
answered "Enabled" and the check never ran (a user's log, 2026-12-22, bug-038).
"""
import logging
import sys
import threading
import types

import pytest

WAIT = 10
NO_ROW = object()


@pytest.fixture
def owner(plugin, pmod, monkeypatch):
    """The elected process over a settings row the test can change. Yields (plugin, row, fired)."""
    if not pmod.PYTZ_AVAILABLE:
        pytest.skip("pytz not installed")
    row = types.SimpleNamespace(settings=NO_ROW)

    def first():
        return None if row.settings is NO_ROW else row

    models = types.ModuleType("apps.plugins.models")
    models.PluginConfig = types.SimpleNamespace(objects=types.SimpleNamespace(
        filter=lambda **k: types.SimpleNamespace(first=first)))
    monkeypatch.setitem(sys.modules, "apps.plugins.models", models)
    monkeypatch.setattr(pmod, "_scheduler_initialized", False)
    monkeypatch.setattr(pmod, "_bg_scheduler_thread", None)
    # One claim per expression and minute, shared by every test in this process.
    monkeypatch.setattr(pmod, "_scheduler_last_fired", {})
    monkeypatch.setattr(pmod.PluginConfig, "SCHEDULER_CHECK_INTERVAL", 0.02)
    monkeypatch.setattr(plugin, "_acquire_scheduler_lock", lambda: True)
    monkeypatch.setattr(plugin, "_scheduler_lock_taken_over", lambda: False)
    monkeypatch.setattr(plugin, "_dispatcharr_timezone", lambda: "UTC")
    fired = threading.Event()
    monkeypatch.setattr(plugin, "_run_scheduled_check", lambda settings: fired.set())
    plugin.check_progress = {"status": "idle"}
    yield plugin, row, fired
    plugin._stop_background_scheduler()


def _save_from_another_worker(plugin, row, monkeypatch, schedule):
    row.settings = {"scheduled_times": schedule}
    monkeypatch.setattr(plugin, "_owns_scheduler_lock", lambda: False)
    return plugin.update_schedule_action(dict(row.settings), logging.getLogger("test"))


@pytest.mark.parametrize("at_start", [
    NO_ROW, {}, {"scheduled_times": ""}, {"scheduled_times": "  "}, {"scheduled_times": "not a cron"},
], ids=["no settings row", "no settings", "empty", "blank", "invalid"])
def test_a_schedule_saved_later_runs(owner, monkeypatch, at_start):
    plugin, row, fired = owner
    row.settings = at_start
    plugin._init_scheduler()

    answer = _save_from_another_worker(plugin, row, monkeypatch, "* * * * *")

    assert "Enabled" in answer["message"]
    assert fired.wait(WAIT), "Save Schedule answered Enabled, but the check never started"


def test_no_check_runs_while_the_schedule_is_empty(owner, pmod):
    plugin, row, fired = owner
    row.settings = {"scheduled_times": ""}
    plugin._init_scheduler()

    assert pmod._bg_scheduler_thread is not None and pmod._bg_scheduler_thread.is_alive()
    assert not fired.wait(0.5)   # about 25 passes of the loop
