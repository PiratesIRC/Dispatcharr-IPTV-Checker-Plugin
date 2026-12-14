"""A check whose process is killed keeps its finished rows and is reported as stopped.

Measured on 2026-12-13 in a Dispatcharr dev container: a manual check runs in a thread inside a
Celery worker process. Celery replaces a worker process that went over its memory limit as soon as
its current task returns, and it does not know about the thread. The check ended at 3 of 60 streams
with no results file and no log line, and View Status kept saying "Checking streams 3/60".

The rows of an unfinished check live in their own file. results.json is written only by a check that
reached its end, because rename, move and delete read it, and a channel of which only some streams
were probed must never be judged by them.
"""
import json
import os
import time

import pytest

PID = 4242
SETTINGS = {"stream_check_delay": 0, "dead_connection_retries": 0, "parallel_workers": 1}


@pytest.fixture(autouse=True)
def _env(plugin, pmod, monkeypatch):
    plugin.load_progress = {"current": 0, "total": 0, "status": "idle"}
    plugin.check_progress = {"current": 0, "total": 0, "status": "idle"}
    monkeypatch.setattr(pmod, "_container_boot_token", lambda: "boot:1")
    monkeypatch.setattr(plugin, "_record_streams_checked", lambda *a, **k: True)
    monkeypatch.setattr(plugin, "_trigger_frontend_refresh", lambda *a, **k: True)


@pytest.fixture
def procs(pmod, monkeypatch):
    """The process table: pid -> start time. This process is in it."""
    table = {os.getpid(): "10", PID: "77"}
    monkeypatch.setattr(pmod, "_process_start_ticks", lambda pid: table.get(pid))
    return table


def _streams(n):
    return [{"channel_id": i, "channel_name": "Sample %d" % i, "stream_id": 100 + i,
             "stream_url": "http://example.invalid/%d" % i} for i in range(n)]


def _row(status="Alive", **extra):
    return {"status": status, "format": "HD", "framerate_num": 30, "ffprobe_data": {}, **extra}


class _Killed(BaseException):
    """Ends the check the way a killed process does: no except clause saves anything."""


def _interrupt(plugin, quiet_logger, monkeypatch, mode, after=3, total=6, status="Alive"):
    seen = []

    def check(stream, *a, **k):
        if len(seen) == after:
            raise _Killed()
        seen.append(stream)
        return _row(status)

    monkeypatch.setattr(plugin, "check_stream", check)
    with pytest.raises(_Killed):
        getattr(plugin, "_process_streams_" + mode)(_streams(total), dict(SETTINGS), quiet_logger)


def _progress(plugin, **over):
    data = {"current": 3, "total": 6, "status": "running", "start_time": time.time(),
            "boot_token": "boot:1", "worker_pid": PID, "worker_start": "77"}
    data.update(over)
    with open(plugin.progress_file, "w") as f:
        json.dump(data, f)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_results(plugin, rows, age=0):
    with open(plugin.results_file, "w") as f:
        json.dump(rows, f)
    when = time.time() - age
    os.utime(plugin.results_file, (when, when))


# --- the rows survive -------------------------------------------------------------

@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_finished_rows_survive_a_killed_check(plugin, quiet_logger, monkeypatch, mode):
    _interrupt(plugin, quiet_logger, monkeypatch, mode)
    partial = plugin._load_partial_results()
    assert partial["total"] == 6
    assert sorted(r["stream_id"] for r in partial["rows"]) == [100, 101, 102]


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_a_killed_check_never_writes_the_results_file(plugin, quiet_logger, monkeypatch, mode):
    _interrupt(plugin, quiet_logger, monkeypatch, mode)
    assert not os.path.exists(plugin.results_file)


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_a_finished_check_saves_results_and_removes_the_partial_file(
        plugin, quiet_logger, monkeypatch, mode):
    monkeypatch.setattr(plugin, "check_stream", lambda *a, **k: _row())
    getattr(plugin, "_process_streams_" + mode)(_streams(4), dict(SETTINGS), quiet_logger)
    assert len(_read(plugin.results_file)) == 4
    assert not os.path.exists(plugin._partial_results_file())


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_a_retry_replaces_the_first_row(plugin, quiet_logger, monkeypatch, pmod, mode):
    """The partial file is kept here by making the final save fail."""
    monkeypatch.setattr(pmod.time, "sleep", lambda s: None)
    monkeypatch.setattr(plugin._stop_event, "wait", lambda *a: False)
    answers = [_row("Dead", error_type="Timeout"), _row("Alive", error_type=None)]
    monkeypatch.setattr(plugin, "check_stream", lambda *a, **k: answers.pop(0))
    real = plugin._save_json_file

    def save(path, data, indent=None):
        if path == plugin.results_file:
            raise OSError("disk full")
        return real(path, data, indent=indent)

    monkeypatch.setattr(plugin, "_save_json_file", save)
    getattr(plugin, "_process_streams_" + mode)(
        _streams(1), dict(SETTINGS, dead_connection_retries=1), quiet_logger)
    assert answers == []
    assert [r["status"] for r in plugin._load_partial_results()["rows"]] == ["Alive"]


def test_a_failed_final_save_keeps_the_partial_rows(plugin, quiet_logger, monkeypatch):
    """The real save logs its error and returns False; it does not raise."""
    monkeypatch.setattr(plugin, "check_stream", lambda *a, **k: _row())
    os.mkdir(plugin.results_file)  # os.replace onto a directory fails
    plugin._process_streams_sequential(_streams(2), dict(SETTINGS), quiet_logger)
    assert len(plugin._load_partial_results()["rows"]) == 2


def test_a_new_check_discards_the_previous_partial_rows(plugin, quiet_logger, monkeypatch):
    _interrupt(plugin, quiet_logger, monkeypatch, "sequential", after=3)
    _interrupt(plugin, quiet_logger, monkeypatch, "sequential", after=1)
    assert len(plugin._load_partial_results()["rows"]) == 1


def test_rows_of_another_run_are_ignored_and_its_file_is_not_removed(plugin):
    """Two processes can each run a manual check, because the thread guard is per process."""
    first = plugin._start_partial_results(5)
    second = plugin._start_partial_results(9)
    plugin._add_partial_result(first, {"channel_id": 1, "stream_id": 1, **_row()})
    plugin._add_partial_result(second, {"channel_id": 2, "stream_id": 2, **_row()})
    plugin._clear_partial_results(first)
    partial = plugin._load_partial_results()
    assert partial["total"] == 9
    assert [r["stream_id"] for r in partial["rows"]] == [2]


def test_a_half_written_last_line_is_skipped(plugin):
    run = plugin._start_partial_results(5)
    plugin._add_partial_result(run, {"channel_id": 1, "stream_id": 1, **_row()})
    with open(plugin._partial_results_file(), "a") as f:
        f.write('\n{"run": "' + run + '", "row": {"chan')
    assert len(plugin._load_partial_results()["rows"]) == 1
    plugin._add_partial_result(run, {"channel_id": 2, "stream_id": 2, **_row()})
    assert len(plugin._load_partial_results()["rows"]) == 2


def test_an_unwritable_partial_file_does_not_stop_the_check(
        plugin, quiet_logger, monkeypatch, tmp_path):
    (tmp_path / "file").write_text("x")
    monkeypatch.setattr(plugin, "_partial_results_file", lambda: str(tmp_path / "file" / "x"))
    monkeypatch.setattr(plugin, "check_stream", lambda *a, **k: _row())
    plugin._process_streams_sequential(_streams(2), dict(SETTINGS), quiet_logger)
    assert len(_read(plugin.results_file)) == 2


# --- the status is honest ---------------------------------------------------------

def test_progress_records_its_writer(plugin, procs):
    plugin._save_progress()
    data = _read(plugin.progress_file)
    assert (data["worker_pid"], data["worker_start"]) == (os.getpid(), "10")


def test_status_reports_a_dead_process_at_once(plugin, quiet_logger, monkeypatch, procs):
    _interrupt(plugin, quiet_logger, monkeypatch, "sequential")
    _progress(plugin)
    del procs[PID]
    message = plugin.view_status_action({}, quiet_logger)["message"]
    assert "3 of 6" in message and "stopped" in message
    assert "Alive: 3" in message
    assert "Checking streams" not in message
    assert len(message) <= 270
    assert _read(plugin.progress_file)["status"] == "idle"


def test_a_recycled_pid_is_not_the_writer(plugin, quiet_logger, procs):
    _progress(plugin)
    procs[PID] = "999"
    assert "Checking streams" not in plugin.view_status_action({}, quiet_logger)["message"]


@pytest.mark.parametrize("over", [
    {},                                          # the writer is alive
    {"boot_token": "other:9"},                   # another container: its pids mean nothing here
    {"worker_pid": None, "worker_start": None},  # written by the previous release
])
def test_a_check_not_proven_dead_still_shows_progress(plugin, quiet_logger, procs, over):
    if over:
        del procs[PID]
    _progress(plugin, **over)
    assert "Checking streams 3/6" in plugin.view_status_action({}, quiet_logger)["message"]


def test_no_process_table_proves_nothing(plugin, quiet_logger, procs):
    procs.clear()
    _progress(plugin)
    assert "Checking streams 3/6" in plugin.view_status_action({}, quiet_logger)["message"]


def test_startup_clears_a_dead_writer_without_the_quiet_period(plugin, procs):
    _progress(plugin)
    del procs[PID]
    plugin._normalize_stale_progress()
    assert _read(plugin.progress_file)["status"] == "idle"


def test_a_live_check_does_not_show_its_partial_rows(plugin, quiet_logger, procs):
    run = plugin._start_partial_results(6)
    plugin._add_partial_result(run, {"channel_id": 1, "stream_id": 1, **_row()})
    _write_results(plugin, [_row("Dead")], age=60)
    _progress(plugin)
    assert "Dead" in plugin.view_table_action({}, quiet_logger)["message"]


def test_a_later_finished_check_outranks_old_partial_rows(plugin, quiet_logger):
    run = plugin._start_partial_results(6)
    plugin._add_partial_result(run, {"channel_id": 1, "stream_id": 1, **_row()})
    old = time.time() - 600
    os.utime(plugin._partial_results_file(), (old, old))
    _write_results(plugin, [_row(), _row()])
    assert "Last Check Results (2 streams)" in plugin.view_status_action({}, quiet_logger)["message"]


def test_stopped_before_the_first_stream_still_says_so(plugin, quiet_logger):
    plugin._start_partial_results(6)
    assert "0 of 6" in plugin.view_status_action({}, quiet_logger)["message"]


# --- what may use the partial rows ------------------------------------------------

def test_csv_export_uses_and_labels_partial_rows(
        plugin, pmod, quiet_logger, monkeypatch, tmp_path):
    monkeypatch.setattr(pmod.PluginConfig, "EXPORTS_DIR", str(tmp_path))
    _interrupt(plugin, quiet_logger, monkeypatch, "sequential")
    out = plugin.export_results_action({}, quiet_logger)
    assert "3 of 6" in out["message"]
    text = next(tmp_path.glob("iptv_checker_results_*.csv")).read_text(encoding="utf-8")
    assert "# Partial results: 3 of 6 streams" in text
    assert "Sample 2" in text


@pytest.mark.parametrize("action", [
    "rename_channels_action", "move_dead_channels_action", "delete_dead_channels_action",
    "rename_low_framerate_channels_action", "move_low_framerate_channels_action",
    "add_video_format_suffix_action", "rename_black_screen_channels_action",
    "move_black_screen_channels_action", "restore_channels_action",
])
def test_channel_changes_never_read_partial_rows(plugin, quiet_logger, monkeypatch, action):
    _interrupt(plugin, quiet_logger, monkeypatch, "sequential", status="Dead")

    def refuse():
        raise AssertionError("a channel-changing action read the partial rows")

    monkeypatch.setattr(plugin, "_load_partial_results", refuse)
    out = getattr(plugin, action)({"auto_delete_confirmation": "DELETE"}, quiet_logger)
    assert out["status"] == "error"
