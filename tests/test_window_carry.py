"""A scheduled check that spans several windows must end with the rows of every window.

Measured 2026-12-16 on the live container: a list of about 9,270 streams took three
23:00 to 05:00 windows (3,499, 3,808 and 2,039 streams). The last window resumed with the
2,039 streams left and wrote only those rows to results.json, so the report, the CSV,
Restore Recovered Channels and every rename, move and delete of the window that finished the
list saw about a fifth of the lineup. A channel whose streams were split across windows was
judged on the last window's streams only, so a backup that played on an earlier night was
ignored.

The rows of the earlier windows are kept in results_window.json, tied to the run by the
started_at value of pending_resume.json, and merged into results.json when the list
continues.
"""
import json
import os
from datetime import datetime, timedelta

import pytz

TZ = pytz.timezone("America/Chicago")
RUN = "2026-12-12T05:00:07Z"


def _row(channel_id, stream_id, status):
    return {"channel_id": channel_id, "stream_id": stream_id, "status": status}


def _open_window(plugin):
    plugin._active_window_end = datetime.now(TZ) + timedelta(hours=4)
    plugin._active_window_tz = TZ


def _write_pending(plugin, remaining=(5,), started_at=RUN):
    with open(plugin.pending_resume_file, "w") as f:
        json.dump({"started_at": started_at, "remaining_stream_ids": list(remaining)}, f)


def _write_carry(plugin, rows, started_at=RUN):
    with open(plugin._window_results_file(), "w") as f:
        json.dump({"started_at": started_at, "rows": rows}, f)


def _read(path):
    with open(path) as f:
        return json.load(f)


# --- merging -------------------------------------------------------------------

def test_merge_keeps_older_rows_and_lets_a_newer_row_win(plugin):
    older = [_row(1, 11, "Alive"), _row(2, 22, "Dead")]
    newer = [_row(2, 22, "Alive"), _row(3, 33, "Dead")]

    merged = plugin._merge_result_rows(older, newer)

    assert merged == [_row(1, 11, "Alive"), _row(2, 22, "Alive"), _row(3, 33, "Dead")]


def test_merge_keeps_one_stream_on_two_channels_as_two_rows(plugin):
    merged = plugin._merge_result_rows([_row(1, 50, "Alive")], [_row(2, 50, "Dead")])

    assert len(merged) == 2


# --- which saved rows belong to this run ------------------------------------------

def test_saved_rows_of_another_run_are_ignored(plugin):
    _write_pending(plugin, started_at=RUN)
    _write_carry(plugin, [_row(1, 11, "Alive")], started_at="2026-11-01T05:00:00Z")

    assert plugin._load_window_carry() == []


def test_saved_rows_without_a_pending_file_are_ignored(plugin):
    _write_carry(plugin, [_row(1, 11, "Alive")])

    assert plugin._load_window_carry() == []


def test_saved_rows_of_this_run_are_returned(plugin):
    _write_pending(plugin)
    _write_carry(plugin, [_row(1, 11, "Alive")])

    assert plugin._load_window_carry() == [_row(1, 11, "Alive")]


# --- the check thread saves results -----------------------------------------------

def test_a_resumed_window_writes_the_rows_of_both_windows(plugin, quiet_logger):
    _open_window(plugin)
    plugin._window_carry_rows = [_row(1, 11, "Alive")]

    plugin._save_final_results("run", [_row(2, 22, "Dead")], quiet_logger)

    assert _read(plugin.results_file) == [_row(1, 11, "Alive"), _row(2, 22, "Dead")]


def test_a_check_with_no_saved_rows_writes_its_own_rows(plugin, quiet_logger):
    plugin._save_final_results("run", [_row(2, 22, "Dead")], quiet_logger)

    assert _read(plugin.results_file) == [_row(2, 22, "Dead")]


def test_a_window_closing_mid_list_saves_its_rows_for_the_next_window(plugin, quiet_logger):
    _open_window(plugin)
    _write_pending(plugin, remaining=(99,))
    plugin._window_carry_rows = [_row(1, 11, "Alive")]

    plugin._save_final_results("run", [_row(2, 22, "Dead")], quiet_logger)

    saved = _read(plugin._window_results_file())
    assert saved["started_at"] == RUN
    assert saved["rows"] == [_row(1, 11, "Alive"), _row(2, 22, "Dead")]


def test_the_window_that_finishes_the_list_removes_the_saved_rows(plugin, quiet_logger):
    """_mark_stream_done deletes pending_resume.json on the last stream, so absent means finished."""
    _open_window(plugin)
    _write_carry(plugin, [_row(1, 11, "Alive")])

    plugin._save_final_results("run", [_row(2, 22, "Dead")], quiet_logger)

    assert not os.path.exists(plugin._window_results_file())


def test_saved_rows_are_not_touched_when_results_cannot_be_written(plugin, quiet_logger, monkeypatch):
    """Otherwise the saved rows would be refilled from an older results.json."""
    _open_window(plugin)
    _write_pending(plugin, remaining=(99,))
    _write_carry(plugin, [_row(1, 11, "Alive")])
    monkeypatch.setattr(plugin, "_save_json_file", lambda *a, **k: False)

    plugin._save_final_results("run", [_row(2, 22, "Dead")], quiet_logger)

    assert _read(plugin._window_results_file())["rows"] == [_row(1, 11, "Alive")]


def test_a_stopped_window_saves_what_it_probed_but_not_results_json(plugin, quiet_logger):
    """A plugin reload stops the scan; the streams it probed are no longer pending."""
    _open_window(plugin)
    _write_pending(plugin, remaining=(99,))
    plugin._window_carry_rows = [_row(1, 11, "Alive")]
    plugin._stop_event.set()

    plugin._save_final_results(
        "run", [_row(2, 22, "Dead"), {**_row(3, 33, "Dead"), "error_type": "Cancelled"}],
        quiet_logger)

    assert not os.path.exists(plugin.results_file)
    assert _read(plugin._window_results_file())["rows"] == [_row(1, 11, "Alive"), _row(2, 22, "Dead")]


def test_a_manual_check_does_not_save_window_rows(plugin, quiet_logger):
    _write_pending(plugin, remaining=(99,))

    plugin._save_final_results("run", [_row(2, 22, "Dead")], quiet_logger)

    assert not os.path.exists(plugin._window_results_file())


def test_the_saved_rows_are_written_through_the_owner_only_save(plugin, quiet_logger, monkeypatch):
    """The Plugin Hub scans the release with CodeQL; every state file goes through _save_json_file."""
    _open_window(plugin)
    _write_pending(plugin, remaining=(99,))
    real_save = plugin._save_json_file
    saved = []

    def spy(path, data, indent=None):
        saved.append(path)
        return real_save(path, data, indent=indent)

    monkeypatch.setattr(plugin, "_save_json_file", spy)

    plugin._save_final_results("run", [_row(2, 22, "Dead")], quiet_logger)

    assert plugin._window_results_file() in saved


# --- resuming -----------------------------------------------------------------

def test_resume_keeps_rows_of_channels_that_still_exist(plugin, pmod, quiet_logger):
    _write_pending(plugin)
    _write_carry(plugin, [_row(1, 11, "Alive"), _row(3, 33, "Dead")])
    pmod.Channel.objects.live_ids = [1]

    rows = plugin._carry_rows_for_resume(quiet_logger)

    assert rows == [_row(1, 11, "Alive")]
    assert _read(plugin._window_results_file())["rows"] == [_row(1, 11, "Alive")]


def test_resume_keeps_every_row_when_the_channel_lookup_fails(plugin, pmod, quiet_logger, monkeypatch, caplog):
    """The deleted-channel filter is a backstop: a database error keeps the rows unfiltered,
    logs a warning, and lets the window run, instead of stopping the window (DR-010)."""
    _write_pending(plugin)
    _write_carry(plugin, [_row(1, 11, "Alive"), _row(3, 33, "Dead")])

    def broken_filter(**kwargs):
        raise RuntimeError("database is unavailable")
    monkeypatch.setattr(pmod.Channel.objects, "filter", broken_filter)

    with caplog.at_level("WARNING"):
        rows = plugin._carry_rows_for_resume(quiet_logger)

    assert rows == [_row(1, 11, "Alive"), _row(3, 33, "Dead")]
    assert _read(plugin._window_results_file())["rows"] == rows
    assert any("RuntimeError" in r.getMessage() and r.levelname == "WARNING" for r in caplog.records)
    assert not any("database is unavailable" in r.getMessage() for r in caplog.records)


def test_resume_takes_in_the_rows_of_a_process_that_was_killed(plugin, pmod, quiet_logger):
    """A container restart leaves the probed rows only in the partial file, and the resumed
    scan overwrites that file before it checks anything."""
    _write_pending(plugin)
    _open_window(plugin)
    run = plugin._start_partial_results(10)
    plugin._add_partial_result(run, _row(2, 22, "Dead"))
    plugin._active_window_end = None
    _write_carry(plugin, [_row(1, 11, "Alive")])
    pmod.Channel.objects.live_ids = [1, 2]

    rows = plugin._carry_rows_for_resume(quiet_logger)

    assert rows == [_row(1, 11, "Alive"), _row(2, 22, "Dead")]


def test_resume_ignores_the_partial_rows_of_a_manual_check(plugin, pmod, quiet_logger):
    _write_pending(plugin)
    run = plugin._start_partial_results(10)
    plugin._add_partial_result(run, _row(2, 22, "Dead"))
    pmod.Channel.objects.live_ids = [1, 2]

    assert plugin._carry_rows_for_resume(quiet_logger) == []


# --- the reason for all of this -------------------------------------------------

def test_a_channel_split_across_windows_is_judged_on_all_its_streams(plugin, quiet_logger):
    """Night one found the backup stream Alive; night two found the main stream Dead."""
    _open_window(plugin)
    plugin._window_carry_rows = [_row(7, 71, "Alive")]

    plugin._save_final_results("run", [_row(7, 72, "Dead")], quiet_logger)

    results = _read(plugin.results_file)
    assert 7 not in plugin._channels_where(results, lambda r: r.get("status") == "Dead")
    # Negative control: the second night's rows alone judge the channel Dead.
    assert 7 in plugin._channels_where([_row(7, 72, "Dead")], lambda r: r.get("status") == "Dead")


# --- through _execute_scheduled_check ---------------------------------------------

def _drive(plugin, monkeypatch, resumed, rows_written):
    for name in ("export_results_action", "restore_channels_action", "_trigger_stream_mapparr"):
        monkeypatch.setattr(plugin, name, lambda *a, **k: {"status": "ok", "message": "", "restored": 0})
    monkeypatch.setattr(plugin, "_build_and_deliver_report", lambda *a, **k: (None, []))
    monkeypatch.setattr(plugin, "_setup_window_state", lambda *a, **k: _open_window(plugin) or True)
    monkeypatch.setattr(plugin, "_apply_pending_resume_to_loaded_channels", lambda *a, **k: resumed)
    monkeypatch.setattr(plugin, "load_groups_action", lambda *a, **k: {"status": "ok", "message": "loaded"})
    monkeypatch.setattr(plugin, "_seed_pending_from_loaded_channels",
                        lambda *a, **k: _write_pending(plugin, started_at="2026-12-14T05:00:00Z"))

    def fake_check(*args, **kwargs):
        plugin._save_final_results("run", rows_written, plugin._quiet)
        return {"status": "ok", "message": "started"}

    monkeypatch.setattr(plugin, "check_streams_action", fake_check)
    plugin.check_progress = {"status": "idle"}


def test_a_resumed_scheduled_window_ends_with_both_windows_in_results(plugin, pmod, monkeypatch, quiet_logger):
    plugin._quiet = quiet_logger
    _write_pending(plugin)
    _write_carry(plugin, [_row(1, 11, "Alive")])
    pmod.Channel.objects.live_ids = [1, 2]

    def finish_list(*args, **kwargs):
        os.remove(plugin.pending_resume_file)  # the last stream was marked done
        plugin._save_final_results("run", [_row(2, 22, "Dead")], quiet_logger)
        return {"status": "ok", "message": "started"}

    _drive(plugin, monkeypatch, resumed=True, rows_written=None)
    monkeypatch.setattr(plugin, "check_streams_action", finish_list)

    plugin._execute_scheduled_check({"schedule_window_enabled": True})

    assert _read(plugin.results_file) == [_row(1, 11, "Alive"), _row(2, 22, "Dead")]
    assert not os.path.exists(plugin._window_results_file())
    assert plugin._window_carry_rows is None


def test_a_fresh_scheduled_load_drops_rows_saved_by_an_older_run(plugin, monkeypatch, quiet_logger):
    plugin._quiet = quiet_logger
    _write_carry(plugin, [_row(1, 11, "Alive")])
    _drive(plugin, monkeypatch, resumed=False, rows_written=[_row(2, 22, "Dead")])

    plugin._execute_scheduled_check({"schedule_window_enabled": True})

    assert _read(plugin.results_file) == [_row(2, 22, "Dead")]
