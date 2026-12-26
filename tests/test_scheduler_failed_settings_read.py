"""One failed read of the saved settings must not change what the scheduler does.

The owner's loop used to treat a failed read as a successful read of the settings it started with:
a reload dropped the schedule just saved and put the startup schedule back, and a check due at that
minute ran with the startup settings. With none saved at startup, that is every default: all channel
groups, no time window.
"""
import logging
import sys
import threading
import types

import pytest

WAIT = 10


@pytest.fixture
def world(plugin, pmod, monkeypatch):
    """The elected process over a settings row whose reads the test can make fail."""
    if not pmod.PYTZ_AVAILABLE:
        pytest.skip("pytz not installed")
    db = types.SimpleNamespace(settings={}, failures=0, failed=threading.Event(), closed=0)

    def first():
        if db.failures:
            db.failures -= 1
            db.failed.set()
            raise RuntimeError("database read failed")
        return types.SimpleNamespace(settings=dict(db.settings))

    def close_old_connections():
        db.closed += 1

    models = types.ModuleType("apps.plugins.models")
    models.PluginConfig = types.SimpleNamespace(objects=types.SimpleNamespace(
        filter=lambda **k: types.SimpleNamespace(first=first)))
    monkeypatch.setitem(sys.modules, "apps.plugins.models", models)
    monkeypatch.setattr(sys.modules["django.db"], "close_old_connections", close_old_connections, raising=False)
    monkeypatch.setattr(pmod, "_scheduler_initialized", False)
    monkeypatch.setattr(pmod, "_bg_scheduler_thread", None)
    monkeypatch.setattr(pmod.PluginConfig, "SCHEDULER_CHECK_INTERVAL", 0.02)
    monkeypatch.setattr(plugin, "_acquire_scheduler_lock", lambda: True)
    monkeypatch.setattr(plugin, "_scheduler_lock_taken_over", lambda: False)
    monkeypatch.setattr(plugin, "_dispatcharr_timezone", lambda: "UTC")
    monkeypatch.setattr(plugin, "_claim_scheduler_fire", lambda expr, minute: True)
    plugin.check_progress = {"status": "idle"}
    db.schedules = []      # every expression the loop compares with the clock
    db.seen = threading.Condition()
    db.due = None

    def cron_matches(expr, now):
        with db.seen:
            db.schedules.append(expr)
            db.seen.notify_all()
        return expr == db.due

    monkeypatch.setattr(plugin, "_cron_matches", cron_matches)
    yield plugin, db
    plugin._stop_background_scheduler()


def _wait_for_schedule(db, expr):
    with db.seen:
        start = len(db.schedules)
        return db.seen.wait_for(lambda: expr in db.schedules[start:], WAIT)


def test_a_saved_schedule_is_picked_up_after_a_failed_read(world):
    plugin, db = world
    db.settings = {"scheduled_times": "0 1 * * *"}
    plugin._init_scheduler()
    assert _wait_for_schedule(db, "0 1 * * *")

    db.settings = {"scheduled_times": "0 2 * * *"}
    db.failures = 1
    plugin._request_scheduler_reload()

    assert db.failed.wait(WAIT)
    assert _wait_for_schedule(db, "0 2 * * *"), "the reload was dropped when its settings read failed"


def test_a_failed_reload_keeps_the_running_schedule(world):
    plugin, db = world
    db.settings = {"scheduled_times": "0 1 * * *"}
    plugin._init_scheduler()
    db.settings = {"scheduled_times": "0 2 * * *"}
    plugin._request_scheduler_reload()
    assert _wait_for_schedule(db, "0 2 * * *")

    db.failures = 10 ** 9
    plugin._request_scheduler_reload()
    assert db.failed.wait(WAIT)
    with db.seen:
        start = len(db.schedules)
        assert db.seen.wait_for(lambda: len(db.schedules) >= start + 5, WAIT)
        assert set(db.schedules[start:]) == {"0 2 * * *"}


def test_a_check_due_during_a_failed_read_uses_the_last_settings_read(world, monkeypatch):
    plugin, db = world
    plugin._init_scheduler()           # nothing saved at startup
    saved = {"scheduled_times": "0 2 * * *", "channel_groups": "News"}
    db.settings = saved
    plugin._request_scheduler_reload()
    assert _wait_for_schedule(db, "0 2 * * *")

    ran, used = threading.Event(), []

    def execute(settings, **kwargs):
        used.append(settings)
        ran.set()

    monkeypatch.setattr(plugin, "_execute_scheduled_check", execute)
    db.failures = 10 ** 9
    db.due = "0 2 * * *"
    assert ran.wait(WAIT)
    assert used[0] == saved


def test_settings_read_for_one_check_are_the_fallback_for_the_next(world):
    """The settings form saves without the reload flag, so only the read at a check sees the edit."""
    plugin, db = world
    db.settings = {"scheduled_times": "0 1 * * *", "channel_groups": "Sports"}
    assert plugin._fresh_settings({})["channel_groups"] == "Sports"
    db.failures = 1
    assert plugin._fresh_settings({})["channel_groups"] == "Sports"


def test_a_check_cannot_change_the_remembered_settings(world):
    plugin, db = world
    db.settings = {"channel_groups": "Sports"}
    plugin._fresh_settings({})["channel_groups"] = "changed"
    db.failures = 2
    plugin._fresh_settings({})["channel_groups"] = "changed"
    assert plugin._fresh_settings({})["channel_groups"] == "Sports"


def test_a_schedule_started_here_replaces_the_remembered_settings(world):
    """Save Schedule in the owner restarts the loop with newer settings than the last read."""
    plugin, db = world
    db.settings = {"channel_groups": "old"}
    plugin._fresh_settings({})
    plugin._start_background_scheduler({"scheduled_times": "0 1 * * *", "channel_groups": "new"})
    db.failures = 1
    assert plugin._fresh_settings({})["channel_groups"] == "new"


def test_a_failed_read_drops_the_connection_and_says_so(world, caplog):
    """Django reuses a broken connection until it is closed, so every later read would fail too."""
    plugin, db = world
    db.failures = 1
    with caplog.at_level(logging.WARNING):
        plugin._fresh_settings({"a": 1})
    assert db.closed == 1
    assert "Could not read the saved settings" in caplog.text
