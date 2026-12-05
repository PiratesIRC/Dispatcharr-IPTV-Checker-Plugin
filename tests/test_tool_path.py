"""Issue #33: find ffprobe and ffmpeg on installs that are not the Docker image.

On a bare-metal Dispatcharr (Proxmox community-scripts LXC on Ubuntu) ffprobe
is /usr/bin/ffprobe. The plugin ran /usr/local/bin/ffprobe, every probe raised
FileNotFoundError, and the generic handler marked every stream Dead with error
type Other. Three changes, each pinned here:

1. A path left at the Docker default that does not exist is replaced by the
   one found on PATH. A path the operator typed is used as typed.
2. A missing binary is its own error type, FFprobe Not Found, and the stream is
   Skipped: it was not judged, so no rename, move or delete acts on it.
3. Validate Settings says when the binary cannot be found or does not run.
"""
import json
import subprocess

DEFAULT_PROBE = "/usr/local/bin/ffprobe"
DEFAULT_MPEG = "/usr/local/bin/ffmpeg"


def _paths(pmod, monkeypatch, existing=(), which=None):
    existing = set(existing)
    monkeypatch.setattr(pmod.Plugin, "_tool_is_executable", staticmethod(lambda p: p in existing))
    monkeypatch.setattr(pmod.shutil, "which", lambda name: (which or {}).get(name))


# ---- _resolve_tool_path -------------------------------------------------

def test_the_docker_default_is_used_when_it_exists(pmod, monkeypatch):
    _paths(pmod, monkeypatch, existing=[DEFAULT_PROBE], which={"ffprobe": "/usr/bin/ffprobe"})
    assert pmod.Plugin._resolve_tool_path(DEFAULT_PROBE, "ffprobe", DEFAULT_PROBE) == DEFAULT_PROBE


def test_a_missing_default_falls_back_to_path(pmod, monkeypatch):
    _paths(pmod, monkeypatch, which={"ffprobe": "/usr/bin/ffprobe"})
    assert pmod.Plugin._resolve_tool_path(DEFAULT_PROBE, "ffprobe", DEFAULT_PROBE) == "/usr/bin/ffprobe"


def test_a_blank_or_absent_setting_counts_as_the_default(pmod, monkeypatch):
    _paths(pmod, monkeypatch, which={"ffprobe": "/usr/bin/ffprobe"})
    assert pmod.Plugin._resolve_tool_path("", "ffprobe", DEFAULT_PROBE) == "/usr/bin/ffprobe"
    assert pmod.Plugin._resolve_tool_path(None, "ffprobe", DEFAULT_PROBE) == "/usr/bin/ffprobe"
    assert pmod.Plugin._resolve_tool_path("  ", "ffprobe", DEFAULT_PROBE) == "/usr/bin/ffprobe"


def test_nothing_on_path_keeps_the_default(pmod, monkeypatch):
    """The error then names the path that was tried."""
    _paths(pmod, monkeypatch)
    assert pmod.Plugin._resolve_tool_path(DEFAULT_PROBE, "ffprobe", DEFAULT_PROBE) == DEFAULT_PROBE


def test_a_typed_path_is_used_as_typed_even_when_missing(pmod, monkeypatch):
    _paths(pmod, monkeypatch, which={"ffprobe": "/usr/bin/ffprobe"})
    assert pmod.Plugin._resolve_tool_path("/opt/ff/ffprobe", "ffprobe", DEFAULT_PROBE) == "/opt/ff/ffprobe"


# ---- check_stream -------------------------------------------------------

def _probe_ok():
    return {"streams": [
        {"codec_type": "video", "index": 0, "width": 1280, "height": 720,
         "r_frame_rate": "30/1", "codec_name": "h264", "pix_fmt": "yuv420p"},
    ], "format": {"format_name": "mpegts"}}


class _Completed:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def _check(plugin, logger, settings=None, retries=0, skip_retries=True):
    stream = {"stream_url": "http://x.invalid/live/someuser/somepass/7.ts", "channel_name": "T", "stream_id": 7}
    merged = {"probe_timeout": 1, "ffprobe_analysis_duration": 1}
    merged.update(settings or {})
    return plugin.check_stream(stream, 1, retries, logger, skip_retries=skip_retries, settings=merged)


def test_check_stream_runs_the_resolved_ffprobe(plugin, pmod, monkeypatch, quiet_logger):
    _paths(pmod, monkeypatch, which={"ffprobe": "/usr/bin/ffprobe"})
    seen = []

    def _run(cmd, *a, **k):
        seen.append(cmd)
        return _Completed(stdout=json.dumps(_probe_ok()))
    monkeypatch.setattr(pmod.subprocess, "run", _run)
    r = _check(plugin, quiet_logger)
    assert seen[0][0] == "/usr/bin/ffprobe"
    assert r["status"] == "Alive"


def test_a_missing_ffprobe_is_skipped_with_its_own_error_type(plugin, pmod, monkeypatch, quiet_logger):
    _paths(pmod, monkeypatch)

    def _run(cmd, *a, **k):
        raise FileNotFoundError(2, "No such file or directory", cmd[0])
    monkeypatch.setattr(pmod.subprocess, "run", _run)
    r = _check(plugin, quiet_logger)
    assert r["status"] == "Skipped"
    assert r["error_type"] == "FFprobe Not Found"
    assert DEFAULT_PROBE in r["error"]
    # A Skipped stream was not judged: write no stats.
    assert r["dispatcharr_metadata"] == {}


def test_a_missing_ffprobe_is_not_retried(plugin, pmod, monkeypatch, quiet_logger):
    _paths(pmod, monkeypatch)
    calls = []

    def _run(cmd, *a, **k):
        calls.append(cmd)
        raise FileNotFoundError(2, "No such file or directory", cmd[0])
    monkeypatch.setattr(pmod.subprocess, "run", _run)
    monkeypatch.setattr(pmod.time, "sleep", lambda s: None)
    _check(plugin, quiet_logger, retries=3, skip_retries=False)
    assert len(calls) == 1


def test_the_error_never_carries_the_stream_url(plugin, pmod, monkeypatch, quiet_logger):
    _paths(pmod, monkeypatch)

    def _run(cmd, *a, **k):
        raise FileNotFoundError(2, "No such file or directory", cmd[0])
    monkeypatch.setattr(pmod.subprocess, "run", _run)
    r = _check(plugin, quiet_logger)
    assert "x.invalid" not in r["error"]
    assert "somepass" not in r["error"]


def test_another_os_error_is_still_dead_other(plugin, pmod, monkeypatch, quiet_logger):
    """Only a missing binary moves to Skipped; nothing else changes class."""
    _paths(pmod, monkeypatch, existing=[DEFAULT_PROBE])

    def _run(cmd, *a, **k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(pmod.subprocess, "run", _run)
    r = _check(plugin, quiet_logger)
    assert r["status"] == "Dead"
    assert r["error_type"] == "Other"


# ---- _analyze_stream_content --------------------------------------------

def test_the_content_pass_runs_the_resolved_ffmpeg(plugin, pmod, monkeypatch, quiet_logger):
    _paths(pmod, monkeypatch, which={"ffmpeg": "/usr/bin/ffmpeg"})
    seen = []

    def _run(cmd, *a, **k):
        seen.append(cmd)
        return _Completed()
    monkeypatch.setattr(pmod.subprocess, "run", _run)
    plugin._analyze_stream_content("http://x/1.ts", 10, {"ffmpeg_path": DEFAULT_MPEG}, quiet_logger)
    assert seen[0][0] == "/usr/bin/ffmpeg"


# ---- Validate Settings --------------------------------------------------

class _Objs:
    def count(self):
        return 1


def _validate(plugin, pmod, monkeypatch, logger, settings):
    monkeypatch.setattr(pmod.Channel, "objects", _Objs(), raising=False)
    monkeypatch.setattr(pmod.ChannelGroup, "objects", _Objs(), raising=False)
    monkeypatch.setattr(pmod.Stream, "objects", _Objs(), raising=False)
    monkeypatch.setattr(plugin, "_get_all_groups", lambda logger: [{"id": 1, "name": "G"}])
    monkeypatch.setattr(plugin, "_get_latest_version", lambda *a, **k: ("x", "Up to date"))
    return plugin.validate_settings_action(settings, logger)


def test_validate_reports_a_missing_ffprobe(plugin, pmod, monkeypatch, quiet_logger):
    _paths(pmod, monkeypatch)

    def _run(cmd, *a, **k):
        raise FileNotFoundError(2, "No such file or directory", cmd[0])
    monkeypatch.setattr(pmod.subprocess, "run", _run)
    res = _validate(plugin, pmod, monkeypatch, quiet_logger, {})
    assert "error" in res and "message" not in res
    assert "ffprobe not found" in res["error"]
    assert DEFAULT_PROBE in res["error"]


def test_validate_runs_ffprobe_version_locally(plugin, pmod, monkeypatch, quiet_logger):
    _paths(pmod, monkeypatch, which={"ffprobe": "/usr/bin/ffprobe"})
    seen = []

    def _run(cmd, *a, **k):
        seen.append(cmd)
        return _Completed(stdout="ffprobe version 6.1.1")
    monkeypatch.setattr(pmod.subprocess, "run", _run)
    res = _validate(plugin, pmod, monkeypatch, quiet_logger, {})
    assert ["/usr/bin/ffprobe", "-version"] in seen
    assert "message" in res and "error" not in res


def test_validate_reports_a_binary_that_fails_to_run(plugin, pmod, monkeypatch, quiet_logger):
    _paths(pmod, monkeypatch, existing=[DEFAULT_PROBE])
    monkeypatch.setattr(pmod.subprocess, "run", lambda cmd, *a, **k: _Completed(returncode=126))
    res = _validate(plugin, pmod, monkeypatch, quiet_logger, {})
    assert "ffprobe did not run" in res["error"]


def test_validate_checks_ffmpeg_only_when_a_content_detector_is_on(plugin, pmod, monkeypatch, quiet_logger):
    _paths(pmod, monkeypatch, existing=[DEFAULT_PROBE, DEFAULT_MPEG])
    seen = []

    def _run(cmd, *a, **k):
        seen.append(cmd[0])
        return _Completed()
    monkeypatch.setattr(pmod.subprocess, "run", _run)
    _validate(plugin, pmod, monkeypatch, quiet_logger, {})
    assert DEFAULT_MPEG not in seen
    seen.clear()
    _validate(plugin, pmod, monkeypatch, quiet_logger, {"black_screen_detection": True})
    assert DEFAULT_MPEG in seen


def test_validate_survives_a_hung_binary(plugin, pmod, monkeypatch, quiet_logger):
    _paths(pmod, monkeypatch, existing=[DEFAULT_PROBE])

    def _run(cmd, *a, **k):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=10)
    monkeypatch.setattr(pmod.subprocess, "run", _run)
    res = _validate(plugin, pmod, monkeypatch, quiet_logger, {})
    assert "ffprobe did not run" in res["error"]
