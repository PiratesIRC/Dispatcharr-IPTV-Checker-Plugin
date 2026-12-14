"""A button check runs as a long Dispatcharr task, and Cancel reaches it from any process.

Dispatcharr 0.34 runs plugin actions in Celery worker processes. Celery replaces a process that
went over its memory limit between tasks, which ended a check left running in a thread. The
check_streams action is therefore declared "async" and stays in its task until the check ends, so
the process is never between tasks while a check runs.

Dispatcharr 0.33 ignores "async" and calls the action inside a web request, so there the action must
still return at once.
"""
import io
import json
import os
import threading
import time
from pathlib import Path

import pytest

PLUGIN_JSON = Path(__file__).resolve().parent.parent / "iptv_checker" / "plugin.json"
PID = 4242
SETTINGS = {"stream_check_delay": 0, "dead_connection_retries": 0,
            "enable_parallel_checking": False}


@pytest.fixture(autouse=True)
def _env(plugin, pmod, monkeypatch):
    plugin.load_progress = {"current": 0, "total": 0, "status": "idle"}
    plugin.check_progress = {"current": 0, "total": 0, "status": "idle"}
    plugin._thread = None
    plugin._thread_lock = threading.Lock()
    table = {os.getpid(): "10", PID: "77"}
    monkeypatch.setattr(pmod, "_process_start_ticks", lambda pid: table.get(pid))
    monkeypatch.setattr(pmod, "_container_boot_token", lambda: "boot:1")
    monkeypatch.setattr(pmod.PluginConfig, "CANCEL_POLL_SECONDS", 0.02)
    monkeypatch.setattr(plugin, "_report_usage", lambda *a, **k: None)
    monkeypatch.setattr(plugin, "_record_streams_checked", lambda *a, **k: True)
    monkeypatch.setattr(plugin, "_trigger_frontend_refresh", lambda *a, **k: True)
    channels = [{"id": i, "name": "Sample %d" % i,
                 "streams": [{"id": 100 + i, "url": "http://example.invalid/%d" % i}]}
                for i in range(5)]
    with open(plugin.loaded_channels_file, "w") as f:
        json.dump(channels, f)
    yield table
    plugin._stop_event.set()
    if plugin._thread:
        plugin._thread.join(5)


def _row(*a, **k):
    return {"status": "Alive", "format": "HD", "framerate_num": 30, "ffprobe_data": {}}


def _in_task(pmod, monkeypatch, value):
    monkeypatch.setattr(pmod, "_in_plugin_task", lambda: value)


def _other_process_is_checking(plugin, **over):
    data = {"current": 2, "total": 5, "status": "running", "start_time": 123.25,
            "boot_token": "boot:1", "worker_pid": PID, "worker_start": "77"}
    data.update(over)
    with open(plugin.progress_file, "w") as f:
        json.dump(data, f)


def _status(plugin):
    with open(plugin.progress_file) as f:
        return json.load(f)["status"]


# --- staying in the task ------------------------------------------------------------

def test_only_the_check_is_declared_async():
    data = json.load(io.open(PLUGIN_JSON, encoding="utf-8"))
    assert [a["id"] for a in data["actions"] if a.get("async")] == ["check_streams"]


def test_the_task_lasts_as_long_as_the_check(plugin, pmod, quiet_logger, monkeypatch):
    _in_task(pmod, monkeypatch, True)
    monkeypatch.setattr(plugin, "check_stream", _row)
    reports = []
    out = plugin.check_streams_action(
        dict(SETTINGS), quiet_logger, {"report_progress": lambda p, m: reports.append((p, m))})
    assert not plugin._thread.is_alive()
    assert "finished" in out["message"] and "Alive: 5" in out["message"]
    assert "Stream check started for 5 streams" in reports[0][1]
    assert all(0 <= p < 100 for p, _ in reports)


def test_outside_a_task_the_action_returns_at_once(plugin, pmod, quiet_logger, monkeypatch):
    """Dispatcharr 0.33, and any caller that runs the action in its own process."""
    _in_task(pmod, monkeypatch, False)
    release = threading.Event()
    monkeypatch.setattr(plugin, "check_stream", lambda *a, **k: release.wait(5) and _row())
    out = plugin.check_streams_action(dict(SETTINGS), quiet_logger, {})
    alive = plugin._thread.is_alive()
    release.set()
    assert alive
    assert "Stream check started for 5 streams" in out["message"]


def test_a_scheduled_check_never_waits(plugin, pmod, quiet_logger, monkeypatch):
    """The scheduler does its own waiting, with its own stop handling."""
    _in_task(pmod, monkeypatch, True)
    release = threading.Event()
    monkeypatch.setattr(plugin, "check_stream", lambda *a, **k: release.wait(5) and _row())
    out = plugin.check_streams_action(dict(SETTINGS), quiet_logger, {"scheduled": True})
    alive = plugin._thread.is_alive()
    release.set()
    assert alive and "started" in out["message"]


def test_a_failing_progress_report_does_not_end_the_check(plugin, pmod, quiet_logger, monkeypatch):
    _in_task(pmod, monkeypatch, True)
    monkeypatch.setattr(plugin, "check_stream", _row)

    def broken(percent, message):
        raise RuntimeError("no websocket")

    out = plugin.check_streams_action(dict(SETTINGS), quiet_logger, {"report_progress": broken})
    assert "finished" in out["message"]


def test_no_celery_task_means_not_in_a_task(pmod):
    assert pmod._in_plugin_task() is False


# --- one check at a time ------------------------------------------------------------

def test_start_is_refused_while_another_process_is_checking(plugin, quiet_logger):
    _other_process_is_checking(plugin)
    out = plugin.check_streams_action(dict(SETTINGS), quiet_logger, {})
    assert "already running" in out["message"]
    assert plugin._thread is None
    with open(plugin.progress_file) as f:
        assert json.load(f)["current"] == 2, "the running check's progress was overwritten"


def test_start_is_allowed_after_the_other_process_died(plugin, quiet_logger, monkeypatch, _env):
    _other_process_is_checking(plugin)
    del _env[PID]
    monkeypatch.setattr(plugin, "check_stream", _row)
    assert "started" in plugin.check_streams_action(dict(SETTINGS), quiet_logger, {})["message"]


# --- cancel -------------------------------------------------------------------------

@pytest.mark.parametrize("parallel", [False, True])
def test_a_cancelled_check_does_not_replace_the_results(
        plugin, quiet_logger, monkeypatch, parallel):
    """Rename, move and delete read results.json. A channel whose backup stream was never reached
    must not be judged by the streams that were."""
    with open(plugin.results_file, "w") as f:
        json.dump([{"status": "Alive", "channel_id": 77}], f)
    old = time.time() - 60
    os.utime(plugin.results_file, (old, old))

    def check(stream, *a, **k):
        if stream["stream_id"] == 101:
            plugin._stop_event.set()
        return _row()

    monkeypatch.setattr(plugin, "check_stream", check)
    plugin.check_streams_action(
        dict(SETTINGS, enable_parallel_checking=parallel, parallel_workers=1), quiet_logger, {})
    plugin._thread.join(5)
    with open(plugin.results_file) as f:
        assert json.load(f) == [{"status": "Alive", "channel_id": 77}]
    assert "stopped early" in plugin.view_status_action({}, quiet_logger)["message"]
    assert all(r.get("error_type") != "Cancelled" for r in plugin._load_partial_results()["rows"])


def test_a_closed_window_still_saves_its_results(plugin, quiet_logger, monkeypatch):
    """A scheduled window that closes part way is normal, and its results are kept as before."""
    done = []
    monkeypatch.setattr(plugin, "_past_window_end", lambda: len(done) >= 2)
    monkeypatch.setattr(plugin, "_mark_stream_done", done.append)
    monkeypatch.setattr(plugin, "check_stream", _row)
    plugin.check_streams_action(dict(SETTINGS), quiet_logger, {"scheduled": True})
    plugin._thread.join(5)
    with open(plugin.results_file) as f:
        assert len(json.load(f)) == 2


@pytest.mark.parametrize("cancelled", [True, False])
def test_a_cancelled_scheduled_check_exports_but_changes_no_channel(
        plugin, pmod, monkeypatch, cancelled):
    called = []
    for name in dir(pmod.Plugin):
        if name.endswith("_channels_action") or name == "add_video_format_suffix_action":
            monkeypatch.setattr(plugin, name,
                                lambda *a, _n=name, **k: called.append(_n) or {"status": "ok"})
    monkeypatch.setattr(plugin, "export_results_action",
                        lambda *a, **k: called.append("export") or {"status": "ok"})
    monkeypatch.setattr(plugin, "load_groups_action", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(pmod.time, "sleep", lambda s: threading.Event().wait(0.02))

    def check(stream, *a, **k):
        if cancelled and stream["stream_id"] == 101:
            plugin._stop_event.set()
        return _row()

    monkeypatch.setattr(plugin, "check_stream", check)
    real_save = plugin._save_progress

    def slow_save():
        """Widen the gap between idle in memory and idle on disk."""
        if plugin.check_progress.get("status") == "idle":
            threading.Event().wait(0.3)
        real_save()

    monkeypatch.setattr(plugin, "_save_progress", slow_save)
    plugin._execute_scheduled_check(dict(SETTINGS, scheduler_rename_dead=True,
                                         scheduler_rename_dead_channels=True,
                                         scheduler_restore_channels=True))
    assert "export" in called
    assert os.path.exists(plugin.results_file) is not cancelled
    assert (called == ["export"]) is cancelled

def test_cancel_in_the_same_process_stops_the_check(plugin, quiet_logger, monkeypatch):
    monkeypatch.setattr(plugin, "check_stream", lambda *a, **k: time.sleep(0.05) or _row())
    plugin.check_streams_action(dict(SETTINGS), quiet_logger, {})
    out = plugin.cancel_check_action({}, quiet_logger)
    plugin._thread.join(5)
    assert "cancelled" in out["message"]
    assert _status(plugin) == "idle"


def test_cancel_from_another_process_stops_the_check(plugin, pmod, quiet_logger, monkeypatch):
    checked = []

    def slow(stream, *a, **k):
        checked.append(stream)
        time.sleep(0.2)
        return _row()

    monkeypatch.setattr(plugin, "check_stream", slow)
    plugin.check_streams_action(dict(SETTINGS), quiet_logger, {})

    other = pmod.Plugin.__new__(pmod.Plugin)
    other.__dict__.update(plugin.__dict__)
    other._stop_event, other._thread = threading.Event(), None
    out = other.cancel_check_action({}, quiet_logger)

    plugin._thread.join(5)
    assert "Cancel requested" in out["message"]
    assert len(checked) < 5
    assert _status(plugin) == "idle"
    assert not os.path.exists(plugin._cancel_request_file())


def test_a_remote_cancel_leaves_the_progress_record_to_the_checking_process(plugin, quiet_logger):
    """Writing idle here would let a second check start while the first is still ending."""
    _other_process_is_checking(plugin)
    plugin.cancel_check_action({}, quiet_logger)
    assert _status(plugin) == "running"


def test_a_cancel_for_an_earlier_check_does_not_stop_a_new_one(plugin, quiet_logger, monkeypatch):
    _other_process_is_checking(plugin)
    plugin.cancel_check_action({}, quiet_logger)
    os.remove(plugin.progress_file)
    monkeypatch.setattr(plugin, "check_stream", lambda *a, **k: time.sleep(0.05) or _row())
    plugin.check_streams_action(dict(SETTINGS), quiet_logger, {})
    plugin._thread.join(5)
    with open(plugin.results_file) as f:
        assert len(json.load(f)) == 5


def test_cancel_after_the_process_died_says_nothing_is_running(plugin, quiet_logger, _env):
    _other_process_is_checking(plugin)
    del _env[PID]
    out = plugin.cancel_check_action({}, quiet_logger)
    assert "No stream check is currently running" in out["message"]
    assert _status(plugin) == "idle"


def test_cancel_with_an_unknown_writer_still_clears_the_record(plugin, quiet_logger):
    """A record from the previous release names no process; Cancel keeps its old behaviour."""
    _other_process_is_checking(plugin, worker_pid=None, worker_start=None)
    out = plugin.cancel_check_action({}, quiet_logger)
    assert "cancelled" in out["message"]
    assert _status(plugin) == "idle"
