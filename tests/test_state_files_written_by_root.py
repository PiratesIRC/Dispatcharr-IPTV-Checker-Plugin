"""State files written by a root process must stay usable by the Dispatcharr web process.

When Dispatcharr runs Celery in its own container, that worker runs as root while the web process
runs as another user. State files are owner-only (0o600), so one written by root could not be read
by the web process (issue #21, reported 2026-12-26 on 1.26.3581125).
"""
import json
import os
import stat
import sys

import pytest

WORKER = (1000, 1001)

real_root = pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() != 0,
    reason="needs a real root process on Linux")


@pytest.fixture
def handed(pmod, monkeypatch):
    """Pretend to be root and record each file handed over, as {inode: (uid, gid)}.

    The inode survives the rename that ends a save, so it names the published file.
    """
    given = {}
    monkeypatch.setattr(pmod.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(pmod.os, "fchown",
                        lambda fd, uid, gid: given.__setitem__(os.fstat(fd).st_ino, (uid, gid)),
                        raising=False)
    monkeypatch.setattr(pmod.Plugin, "_folder_owner_ids", staticmethod(lambda folder: WORKER),
                        raising=False)
    monkeypatch.setattr(pmod.Plugin, "_is_root_owned", staticmethod(lambda st: True), raising=False)
    return given


def _owner(handed, path):
    return handed.get(os.stat(path).st_ino)


def _read(path):
    with open(path) as f:
        return json.load(f)


def _state_file(path, text="{}"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    return path


def test_a_state_file_saved_by_root_is_given_to_the_worker_user(plugin, handed):
    assert plugin._save_json_file(plugin.pending_resume_file, {"a": 1}) is True
    assert _owner(handed, plugin.pending_resume_file) == WORKER
    assert _read(plugin.pending_resume_file) == {"a": 1}


def test_a_process_that_is_not_root_changes_no_owner(plugin, pmod, handed, monkeypatch):
    monkeypatch.setattr(pmod.os, "geteuid", lambda: 1000, raising=False)
    _state_file(pmod.PluginConfig.RESULTS_FILE)
    assert plugin._save_json_file(plugin.results_file, []) is True
    plugin._hand_state_files_to_worker()
    assert handed == {}


def test_a_refused_owner_change_does_not_lose_the_save(plugin, pmod, handed, monkeypatch, caplog):
    def refuse(fd, uid, gid):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(pmod.os, "fchown", refuse, raising=False)
    monkeypatch.setattr(pmod, "_OWNER_CHANGE_WARNED", False, raising=False)
    with caplog.at_level("WARNING"):
        assert plugin._save_json_file(plugin.results_file, [1]) is True
        assert plugin._save_json_file(plugin.results_file, [2]) is True
    assert _read(plugin.results_file) == [2]
    assert len([r for r in caplog.records if "written as root" in r.getMessage()]) == 1


def test_the_owner_record_and_the_reload_flag_are_given_too(plugin, pmod, handed):
    lock = pmod.PluginConfig.SCHEDULER_LOCK_FILE
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    assert plugin._elect_scheduler_lock_at(lock) is True
    assert _owner(handed, lock) == WORKER

    plugin._request_scheduler_reload()
    assert _owner(handed, pmod.PluginConfig.SCHEDULER_RELOAD_FLAG) == WORKER


def test_a_reclaimed_owner_record_is_given_too(plugin, pmod, handed):
    lock = _state_file(pmod.PluginConfig.SCHEDULER_LOCK_FILE, "not a pid")
    assert plugin._elect_scheduler_lock_at(lock) is True
    assert _owner(handed, lock) == WORKER


def test_the_tally_is_given_after_a_pass(plugin, pmod, handed, quiet_logger):
    ledger = pmod.PluginConfig.STREAM_COUNT_LEDGER_FILE
    os.makedirs(os.path.dirname(ledger), exist_ok=True)
    assert plugin._record_streams_checked(5, "parallel", quiet_logger) is True
    assert _owner(handed, ledger) == WORKER


def test_files_left_root_owned_by_an_earlier_version_are_given_at_start(pmod, handed, monkeypatch):
    path = _state_file(pmod.PluginConfig.PENDING_RESUME_FILE)
    monkeypatch.setattr(pmod.Plugin, "_init_scheduler", lambda self: None)
    pmod.Plugin()
    assert _owner(handed, path) == WORKER


def test_a_file_of_another_plugin_is_left_alone(plugin, pmod, handed):
    path = _state_file(pmod.PluginConfig.PENDING_RESUME_FILE)
    other = _state_file(os.path.join(os.path.dirname(path), "another_plugin.json"))
    plugin._hand_state_files_to_worker()
    assert _owner(handed, path) == WORKER
    assert _owner(handed, other) is None


# ---------------- Real processes and real owners (Linux, as root) ----------------

def _as_user(uid, gid, fn):
    """Run fn in a child process with this uid and gid. True when it returned something true."""
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
            code = 0 if fn() else 1
        except BaseException as e:
            print(f"{type(e).__name__}: {e}", file=sys.stderr)
        finally:
            os._exit(code)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0


@pytest.fixture
def worker_dir(plugin, tmp_path):
    """The plugin's files in a folder that belongs to the worker user and that it can reach."""
    parent = tmp_path
    while str(parent) not in ("/tmp", "/"):
        os.chmod(parent, 0o755)
        parent = parent.parent
    folder = tmp_path / "state"
    folder.mkdir()
    os.chmod(folder, 0o755)
    os.chown(folder, *WORKER)
    for name in ("results_file", "pending_resume_file", "loaded_channels_file", "progress_file",
                 "channel_state_file"):
        setattr(plugin, name, str(folder / os.path.basename(getattr(plugin, name))))
    return folder


@real_root
def test_the_worker_user_reads_and_replaces_a_file_saved_by_real_root(plugin, worker_dir):
    path = plugin.pending_resume_file
    assert plugin._save_json_file(path, {"by": "root"}) is True
    st = os.stat(path)
    assert (st.st_uid, st.st_gid) == WORKER
    assert stat.S_IMODE(st.st_mode) == 0o600
    assert _as_user(*WORKER, lambda: plugin._load_json_file(path) == {"by": "root"})
    assert not _as_user(2000, 2000, lambda: plugin._load_json_file(path) == {"by": "root"})
    assert _as_user(*WORKER, lambda: plugin._save_json_file(path, {"by": "worker"}))
    assert plugin._load_json_file(path) == {"by": "worker"}


@real_root
def test_real_root_hands_over_a_file_left_by_an_earlier_version(plugin, worker_dir):
    path = _state_file(plugin.results_file, "[]")
    os.chmod(path, 0o600)
    assert not _as_user(*WORKER, lambda: plugin._load_json_file(path) == [])
    plugin._hand_file_to_worker(path)
    assert _as_user(*WORKER, lambda: plugin._load_json_file(path) == [])


@real_root
def test_real_root_does_not_hand_over_a_file_that_a_link_points_to(plugin, worker_dir, tmp_path):
    soft = tmp_path / "soft"
    soft.write_text("root only")
    hard = tmp_path / "hard"
    hard.write_text("root only")
    os.symlink(soft, plugin.results_file)
    os.link(hard, plugin.pending_resume_file)
    plugin._hand_file_to_worker(plugin.results_file)
    plugin._hand_file_to_worker(plugin.pending_resume_file)
    assert os.stat(soft).st_uid == 0
    assert os.stat(hard).st_uid == 0


@pytest.fixture
def private_folder(pmod, worker_dir, monkeypatch):
    """worker_dir as the plugin's resolved data folder."""
    layout = pmod.types.SimpleNamespace(legacy=False, data_dir=str(worker_dir))
    monkeypatch.setattr(pmod.PluginConfig, "STORAGE_LAYOUT", layout)
    monkeypatch.setattr(pmod.PluginConfig, "LEGACY_PATHS", {})
    monkeypatch.setattr(pmod.Plugin, "_plugin_owner_ids", staticmethod(lambda: WORKER))
    return worker_dir


@real_root
def test_every_file_in_the_private_data_folder_is_given(plugin, private_folder):
    """The storage module writes its own records there, such as migrated.json."""
    record = _state_file(str(private_folder / "migrated.json"))
    plugin._hand_state_files_to_worker()
    assert os.stat(record).st_uid == WORKER[0]


@real_root
def test_a_data_folder_made_by_root_is_given_with_its_files(plugin, private_folder):
    os.chown(private_folder, 0, 0)
    record = _state_file(str(private_folder / "migrated.json"))
    plugin._hand_state_files_to_worker()
    assert os.stat(private_folder).st_uid == WORKER[0]
    assert os.stat(record).st_uid == WORKER[0]


@real_root
def test_a_data_folder_that_is_a_link_is_not_listed(plugin, pmod, private_folder, tmp_path, monkeypatch):
    system = tmp_path / "system"
    record = _state_file(str(system / "shadow"))
    link = tmp_path / "link"
    os.symlink(system, link)
    monkeypatch.setattr(pmod.PluginConfig, "STORAGE_LAYOUT",
                        pmod.types.SimpleNamespace(legacy=False, data_dir=str(link)))
    plugin._hand_state_files_to_worker()
    assert os.stat(record).st_uid == 0
    assert os.stat(system).st_uid == 0


@real_root
def test_a_link_in_place_of_the_reload_flag_is_replaced_not_followed(
        plugin, pmod, private_folder, tmp_path, monkeypatch):
    target = tmp_path / "target"
    target.write_text("root only")
    flag = str(private_folder / "flag")
    monkeypatch.setattr(pmod.PluginConfig, "SCHEDULER_RELOAD_FLAG", flag)
    os.symlink(target, flag)
    plugin._request_scheduler_reload()
    assert target.read_text() == "root only"
    assert os.stat(target).st_uid == 0
    assert os.path.exists(flag) and not os.path.islink(flag)


@real_root
def test_a_link_in_place_of_the_replacement_record_is_not_followed(
        plugin, pmod, private_folder, tmp_path):
    target = tmp_path / "target"
    target.write_text("root only")
    lock = _state_file(str(private_folder / "sched.pid"), "not a pid")
    os.symlink(target, f"{lock}.new.{os.getpid()}")
    assert plugin._elect_scheduler_lock_at(lock) is True
    assert target.read_text() == "root only"
    assert os.stat(target).st_uid == 0
    assert not os.path.islink(lock)
