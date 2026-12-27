"""Dispatcharr with its web and Celery processes in separate containers (DISPATCHARR_ENV=modular).

Both containers share /data, and each has its own boot token. A record with another token used to
mean "left by the container before this one"; here it can belong to a container that is running.
"""
import json
import os
import sys
import threading
import time
import types

import pytest

UWSGI = "/dispatcharrpy/bin/uwsgi --ini /app/docker/uwsgi.modular.ini"
CELERY = ("/dispatcharrpy/bin/python /dispatcharrpy/bin/celery --quiet -A dispatcharr worker "
          "-Q celery,plugins -n default@host --autoscale=6,1")
WEB_TOKEN = "boot:111"
CELERY_TOKEN = "boot:222"
SETTINGS = {"ffprobe_timeout": 1}


@pytest.fixture
def act_as(plugin, pmod, monkeypatch):
    """Make this process a member of the web or the Celery container, or of a single container."""
    def choose(role, env="modular", token=None):
        if env is None:
            monkeypatch.delenv("DISPATCHARR_ENV", raising=False)
        else:
            monkeypatch.setenv("DISPATCHARR_ENV", env)
        cmdline = {"web": UWSGI, "celery": CELERY}[role]
        monkeypatch.setattr(pmod.Plugin, "_read_own_cmdline", lambda self: cmdline)
        mine = token or {"web": WEB_TOKEN, "celery": CELERY_TOKEN}[role]
        monkeypatch.setattr(pmod, "_container_boot_token", lambda: mine)
    return choose


@pytest.fixture
def lock(pmod, monkeypatch, tmp_path):
    path = str(tmp_path / "sched.pid")
    monkeypatch.setattr(pmod.PluginConfig, "SCHEDULER_LOCK_FILE", path)
    return path


def _write(path, text):
    with open(path, "w") as f:
        f.write(text)


def _read(path):
    with open(path) as f:
        return f.read()


def _running(plugin, token, role=None, age=0):
    record = {"current": 5, "total": 100, "status": "running", "start_time": 1000.0,
              "boot_token": token, "worker_pid": 41, "worker_start": "7"}
    if role is not None:
        record["role"] = role
    _write(plugin.progress_file, json.dumps(record))
    then = time.time() - age
    os.utime(plugin.progress_file, (then, then))
    return record


def _status_on_disk(plugin):
    return json.loads(_read(plugin.progress_file))["status"]


# ---------------- Which container this is ----------------

@pytest.mark.parametrize("env, cmdline, role", [
    ("modular", UWSGI, "web"),
    (" Modular ", UWSGI, "web"),
    ("modular", CELERY, "celery"),
    ("modular", "/bin/sh -c nice -n 5 celery -A dispatcharr beat", "celery"),
    ("modular", "/home/celery/venv/bin/uwsgi --ini /app/uwsgi.ini", "web"),
    ("modular", "", ""),
    ("aio", UWSGI, ""),
    ("dev", CELERY, ""),
    (None, UWSGI, ""),
])
def test_the_container_role(plugin, monkeypatch, env, cmdline, role):
    if env is None:
        monkeypatch.delenv("DISPATCHARR_ENV", raising=False)
    else:
        monkeypatch.setenv("DISPATCHARR_ENV", env)
    monkeypatch.setattr(plugin, "_read_own_cmdline", lambda: cmdline)
    assert plugin._container_role() == role


# ---------------- The scheduler record ----------------

def test_a_web_process_leaves_a_celery_record_alone(plugin, act_as, lock):
    act_as("web")
    before = f"41\n{CELERY_TOKEN}\ncelery"
    _write(lock, before)
    assert plugin._acquire_scheduler_lock() is False
    assert _read(lock) == before


@pytest.mark.parametrize("role, expected", [("web", []), ("celery", ["loop", "resume"])])
def test_only_celery_starts_the_loop_and_resumes(plugin, pmod, act_as, lock, monkeypatch, role, expected):
    act_as(role)
    _write(lock, "41\nboot:100\ncelery")
    monkeypatch.setattr(pmod, "_scheduler_initialized", False)
    row = types.SimpleNamespace(settings={"scheduled_times": "0 23 * * *"})
    query = types.SimpleNamespace(first=lambda: row)
    models = types.ModuleType("apps.plugins.models")
    models.PluginConfig = types.SimpleNamespace(
        objects=types.SimpleNamespace(filter=lambda **kw: query))
    monkeypatch.setitem(sys.modules, "apps.plugins", types.ModuleType("apps.plugins"))
    monkeypatch.setitem(sys.modules, "apps.plugins.models", models)
    calls = []
    monkeypatch.setattr(plugin, "_start_background_scheduler", lambda s: calls.append("loop"))
    monkeypatch.setattr(plugin, "_maybe_resume_after_restart", lambda s: calls.append("resume"))
    plugin._init_scheduler()
    assert calls == expected


def test_a_celery_record_at_the_old_path_is_enough(plugin, pmod, act_as, tmp_path, monkeypatch):
    """The rollout keeps two records. One of them missing does not let a web process in."""
    act_as("web")
    old, new = str(tmp_path / "old.pid"), str(tmp_path / "new.pid")
    _write(old, f"41\n{CELERY_TOKEN}\ncelery")
    monkeypatch.setattr(pmod, "_state_paths", lambda name: [old, new])
    assert plugin._acquire_scheduler_lock() is False
    assert not os.path.exists(new)


def test_a_web_process_is_elected_until_celery_has_recorded_itself(plugin, act_as, lock):
    """An earlier release's Celery process writes no role. The schedule must not be left with nobody."""
    act_as("web")
    _write(lock, f"41\n{CELERY_TOKEN}")
    assert plugin._acquire_scheduler_lock() is True
    assert _read(lock) == f"{os.getpid()}\n{WEB_TOKEN}\nweb"


def test_a_celery_process_takes_over_from_a_web_process(plugin, act_as, lock):
    act_as("celery")
    _write(lock, f"41\n{WEB_TOKEN}\nweb")
    assert plugin._acquire_scheduler_lock() is True
    assert _read(lock) == f"{os.getpid()}\n{CELERY_TOKEN}\ncelery"


def test_a_restarted_celery_container_takes_its_old_record(plugin, act_as, lock):
    act_as("celery")
    _write(lock, "41\nboot:100\ncelery")
    assert plugin._acquire_scheduler_lock() is True
    assert _read(lock) == f"{os.getpid()}\n{CELERY_TOKEN}\ncelery"


def test_a_new_record_names_the_role(plugin, act_as, lock):
    act_as("celery")
    assert plugin._acquire_scheduler_lock() is True
    assert _read(lock) == f"{os.getpid()}\n{CELERY_TOKEN}\ncelery"


@pytest.mark.parametrize("env", ["aio", None])
def test_a_single_container_ignores_the_role_and_writes_none(plugin, act_as, lock, env):
    act_as("web", env=env)
    _write(lock, f"41\n{CELERY_TOKEN}\ncelery")
    assert plugin._acquire_scheduler_lock() is True
    assert _read(lock) == f"{os.getpid()}\n{WEB_TOKEN}"


def test_the_role_line_does_not_disturb_the_two_older_lines(plugin, lock):
    _write(lock, f"41\n{CELERY_TOKEN}\ncelery")
    assert plugin._read_scheduler_lock(lock) == (41, CELERY_TOKEN, True)


def test_the_same_pid_in_the_other_container_is_another_process(plugin, act_as, lock):
    act_as("web")
    _write(lock, f"{os.getpid()}\n{CELERY_TOKEN}\ncelery")
    assert plugin._owns_scheduler_lock() is False
    assert plugin._scheduler_lock_taken_over() is True


def test_this_process_owns_a_record_with_its_own_token(plugin, act_as, lock):
    act_as("web")
    _write(lock, f"{os.getpid()}\n{WEB_TOKEN}\nweb")
    assert plugin._owns_scheduler_lock() is True
    assert plugin._scheduler_lock_taken_over() is False


# ---------------- The progress record ----------------

@pytest.mark.parametrize("me, token, writer", [
    ("web", CELERY_TOKEN, "celery"),
    ("celery", WEB_TOKEN, "web"),
    ("web", CELERY_TOKEN, None),
])
def test_a_check_in_the_other_container_is_left_alone(plugin, act_as, me, token, writer):
    act_as(me)
    _running(plugin, token, writer)
    plugin._normalize_stale_progress()
    assert _status_on_disk(plugin) == "running"


@pytest.mark.parametrize("me, token, writer", [
    ("web", CELERY_TOKEN, "celery"),
    ("celery", WEB_TOKEN, "web"),
    ("web", CELERY_TOKEN, None),
])
def test_a_check_in_the_other_container_is_cleared_when_it_goes_quiet(
        plugin, pmod, act_as, me, token, writer):
    act_as(me)
    _running(plugin, token, writer, age=pmod.PluginConfig.PROGRESS_STALE_AFTER_SECONDS + 1)
    plugin._normalize_stale_progress()
    assert _status_on_disk(plugin) == "idle"


@pytest.mark.parametrize("me, writer", [("web", "web"), ("celery", "celery"), ("celery", None)])
def test_a_check_of_this_containers_previous_start_is_cleared_at_once(plugin, act_as, me, writer):
    act_as(me)
    _running(plugin, "boot:100", writer)
    plugin._normalize_stale_progress()
    assert _status_on_disk(plugin) == "idle"


def test_a_single_container_clears_another_token_at_once(plugin, act_as):
    act_as("web", env="aio")
    _running(plugin, CELERY_TOKEN, "celery")
    plugin._normalize_stale_progress()
    assert _status_on_disk(plugin) == "idle"


def test_saved_progress_names_the_role(plugin, act_as):
    act_as("celery")
    plugin.check_progress = {"status": "running"}
    plugin._save_progress()
    assert json.loads(_read(plugin.progress_file))["role"] == "celery"


def test_a_single_container_saves_no_role(plugin, act_as):
    act_as("web", env="aio")
    plugin.check_progress = {"status": "running", "role": "celery"}
    plugin._save_progress()
    assert "role" not in json.loads(_read(plugin.progress_file))


# ---------------- Buttons ----------------

def test_cancel_asks_the_other_container_and_leaves_its_progress(plugin, act_as, quiet_logger):
    act_as("web")
    _running(plugin, CELERY_TOKEN, "celery")
    before = _read(plugin.progress_file)
    out = plugin.cancel_check_action({}, quiet_logger)
    assert "Cancel requested" in out["message"]
    assert json.loads(_read(plugin._cancel_request_file())) == {"start_time": 1000.0}
    assert _read(plugin.progress_file) == before


def _load_one_stream(plugin):
    _write(plugin.loaded_channels_file, json.dumps(
        [{"id": 1, "name": "Sample 1", "streams": [{"id": 11, "name": "s", "url": "http://redacted.com/1"}]}]))


def test_a_second_check_is_refused_while_the_other_container_runs_one(
        plugin, act_as, quiet_logger, monkeypatch):
    act_as("web")
    _load_one_stream(plugin)
    _running(plugin, CELERY_TOKEN, "celery")
    started = []
    monkeypatch.setattr(plugin, "_try_start_thread", lambda *a: started.append(a) or True)
    out = plugin.check_streams_action(dict(SETTINGS), quiet_logger, {})
    assert "already running" in out["message"]
    assert started == []


def test_a_quiet_check_in_the_other_container_does_not_refuse_a_new_one(
        plugin, pmod, act_as, quiet_logger, monkeypatch):
    act_as("web")
    _load_one_stream(plugin)
    _running(plugin, CELERY_TOKEN, "celery", age=pmod.PluginConfig.PROGRESS_STALE_AFTER_SECONDS + 1)
    started = []
    plugin._thread, plugin._thread_lock = None, threading.Lock()
    monkeypatch.setattr(plugin, "_try_start_thread", lambda *a: started.append(a) or True)
    plugin.check_streams_action(dict(SETTINGS), quiet_logger, {})
    assert len(started) == 1


def test_scheduler_status_names_the_celery_container(plugin, pmod, act_as, lock, quiet_logger, monkeypatch):
    act_as("web")
    monkeypatch.setattr(pmod, "_bg_scheduler_thread", None)
    plugin.check_progress = {"status": "idle"}
    _write(lock, f"41\n{CELERY_TOKEN}\ncelery")
    out = plugin.check_scheduler_status_action({"scheduled_times": "0 23 * * *"}, quiet_logger)
    assert "Runs in the Celery container (PID 41)" in out["message"]
    assert "Not running" not in out["message"]
    assert "healthy" not in out["message"], "a web process cannot know that"
