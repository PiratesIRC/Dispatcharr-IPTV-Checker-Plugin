"""An unfinished windowed check must be resumed once per process, not once per copy of the plugin.

Dispatcharr executes plugin.py afresh on every discovery pass, and every copy in the process that
hosts the scheduler wins the election, because the owner record names that process. Each copy then
calls _maybe_resume_after_restart. Only the function that probes the streams is replaced here, so
every real guard between the resume and the probe takes part.
"""
import json
import os
import threading
import time
from datetime import datetime, timedelta

import pytest
import pytz

from tests.test_scheduler_two_copies import second_module  # noqa: F401  (fixture)

SETTINGS = {"schedule_window_enabled": True, "channel_groups": "STL"}
WAIT = 10


def _instance(module, tmp_path):
    inst = module.Plugin.__new__(module.Plugin)
    inst._thread = None
    inst._thread_lock = threading.Lock()
    inst._stop_event = threading.Event()
    inst._active_window_end = None
    inst._active_window_tz = None
    inst._window_carry_rows = None
    inst._restart_resume_active = False
    for name in ("results", "loaded_channels", "pending_resume", "progress", "channel_state"):
        setattr(inst, f"{name}_file", str(tmp_path / f"{name}.json"))
    inst.check_progress = inst._load_progress()
    inst._report_usage = lambda *a, **k: None
    return inst


class Probes:
    """Stands in for the stream probe: records each start, then holds the check open."""

    def __init__(self):
        self.started = []
        self.any_started = threading.Event()
        self.release = threading.Event()

    def attach(self, inst, name):
        def probe(streams, settings, logger):
            self.started.append((name, sorted(s["stream_id"] for s in streams)))
            self.any_started.set()
            self.release.wait(WAIT)
            inst.check_progress["status"] = "idle"
        inst._process_streams_background = probe


def _resume_threads():
    return [t for t in threading.enumerate() if t.name == "iptv-checker-restart-resume"]


@pytest.fixture
def world(pmod, second_module, tmp_path, monkeypatch):  # noqa: F811
    """Two copies of the plugin over one set of state files, with a check left unfinished."""
    monkeypatch.setattr(second_module, "PluginConfig", pmod.PluginConfig)
    for module in (pmod, second_module):   # Windows has no container start token of its own
        monkeypatch.setattr(module, "_container_boot_token", lambda: "boot:1")
    monkeypatch.setattr(pmod.Channel.objects, "live_ids", [1])
    real_sleep = pmod.time.sleep
    monkeypatch.setattr(pmod.time, "sleep", lambda s: real_sleep(min(s, 0.01)))
    first = _instance(pmod, tmp_path)
    end = datetime.now(pytz.UTC) + timedelta(hours=2)
    (tmp_path / "pending_resume.json").write_text(json.dumps({
        "started_at": "2026-12-22T05:00:00Z", "window_end_iso": end.isoformat(), "tz": "UTC",
        "settings_fingerprint": first._settings_fingerprint(SETTINGS),
        "remaining_stream_ids": [11, 22]}), encoding="utf-8")
    (tmp_path / "loaded_channels.json").write_text(json.dumps([
        {"id": 1, "name": "Sample 1", "streams": [{"id": 11, "name": "a", "url": "http://redacted.com/11"},
                                                  {"id": 22, "name": "b", "url": "http://redacted.com/22"}]}]),
        encoding="utf-8")
    probes = Probes()
    probes.attach(first, "first")

    def load_second():
        inst = _instance(second_module, tmp_path)
        probes.attach(inst, "second")
        return inst

    yield first, load_second, probes
    probes.release.set()
    for thread in _resume_threads():
        thread.join(WAIT)
    assert not _resume_threads(), "a resume thread outlived the test"


def _settle(probes, count):
    """Wait until count probes started, or half a second has shown that no more will."""
    deadline = threading.Event()
    for _ in range(50):
        if len(probes.started) >= count:
            return
        deadline.wait(0.01)


def test_one_copy_resumes_the_unfinished_check(world):
    """The positive control: the fixture really does lead from the resume to a probe."""
    first, _load_second, probes = world
    first._maybe_resume_after_restart(SETTINGS)
    assert probes.any_started.wait(WAIT)
    assert probes.started == [("first", [11, 22])]


def test_two_copies_loaded_at_start_resume_it_once(world):
    first, load_second, probes = world
    second = load_second()
    first._maybe_resume_after_restart(SETTINGS)
    second._maybe_resume_after_restart(SETTINGS)
    assert probes.any_started.wait(WAIT)
    _settle(probes, 2)
    assert len(probes.started) == 1, f"the same streams are being probed twice: {probes.started}"


def test_a_copy_loaded_while_the_check_runs_does_not_start_it_again(world):
    """A Plugins page refresh during a scheduled check."""
    first, load_second, probes = world
    first._maybe_resume_after_restart(SETTINGS)
    assert probes.any_started.wait(WAIT)
    load_second()._maybe_resume_after_restart(SETTINGS)
    _settle(probes, 2)
    assert len(probes.started) == 1, f"the same streams are being probed twice: {probes.started}"


def test_a_copy_loaded_while_a_cron_fired_check_runs_does_not_start_it_again(world, monkeypatch):
    """The usual case: the 23:00 check is running and somebody refreshes the Plugins page."""
    first, load_second, probes = world
    monkeypatch.setattr(first, "_dispatcharr_timezone", lambda: "UTC", raising=False)
    settings = {**SETTINGS, "schedule_end_mode": "duration", "schedule_duration_hours": 2}
    run = threading.Thread(target=first._run_scheduled_check, args=(settings,),
                           name="iptv-checker-restart-resume")   # named so the fixture joins it
    run.start()
    assert probes.any_started.wait(WAIT), "the cron-fired check never reached the probe"
    load_second()._maybe_resume_after_restart(settings)
    _settle(probes, 2)
    assert len(probes.started) == 1, f"the same streams are being probed twice: {probes.started}"


def test_the_check_can_be_resumed_again_after_the_first_one_ended(world):
    """The claim is released: a later reload in the same process still resumes."""
    first, load_second, probes = world
    probes.release.set()
    first._maybe_resume_after_restart(SETTINGS)
    for thread in _resume_threads():
        thread.join(WAIT)
    assert probes.started == [("first", [11, 22])]
    load_second()._maybe_resume_after_restart(SETTINGS)
    _settle(probes, 2)
    assert [name for name, _ids in probes.started] == ["first", "second"]


def test_a_copy_loaded_during_a_check_still_fires_the_next_schedule(world, second_module, monkeypatch):  # noqa: F811
    """The new copy reads "running" from disk when it loads. Its scheduler loop must notice that the
    check has ended since, or every later cron minute is queued and none ever runs."""
    first, load_second, _probes = world
    first.check_progress = {"current": 1, "total": 2, "status": "running", "start_time": 1.0}
    first._save_progress()
    second = load_second()
    assert second.check_progress["status"] == "running"

    fired = threading.Event()
    monkeypatch.setattr(second_module.PluginConfig, "SCHEDULER_CHECK_INTERVAL", 0.02)
    second._dispatcharr_timezone = lambda: "UTC"
    second._scheduler_lock_taken_over = lambda: False
    second._cron_matches = lambda expr, now: True
    second._claim_scheduler_fire = lambda expr, minute: True
    second._execute_scheduled_check = lambda settings, **k: fired.set()
    try:
        second._start_background_scheduler({"scheduled_times": "0 23 * * *"})
        assert not fired.wait(0.3), "a check is running, so the schedule must wait"
        first.check_progress["status"] = "idle"
        first._save_progress()
        assert fired.wait(5), "the check has ended, but the schedule is still waiting for it"
    finally:
        second._stop_background_scheduler()


@pytest.mark.parametrize("held", [True, False], ids=["check still runs", "check died"])
def test_a_silent_record_counts_as_running_only_while_a_check_holds_the_lock(world, pmod, held):
    first, load_second, _probes = world
    first.check_progress = {"current": 1, "total": 2, "status": "running", "start_time": 1.0}
    first._save_progress()
    second = load_second()
    old = time.time() - pmod.PluginConfig.PROGRESS_STALE_AFTER_SECONDS - 60
    os.utime(first.progress_file, (old, old))
    lock = pmod._process_lock("scheduled_check")
    if held:
        assert lock.acquire(blocking=False)
    try:
        assert second._check_is_running() is held
    finally:
        if held:
            lock.release()
