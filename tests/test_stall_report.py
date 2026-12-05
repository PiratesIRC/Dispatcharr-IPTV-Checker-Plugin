"""Report-only stall check on the content decode pass.

A stream can pass ffprobe and still stop sending a few seconds later. On
2026-12-02 and 2026-12-03 Dispatcharr switched away from one such stream about
8 s into each tune, while this plugin had recorded it Alive from an 8 s ffprobe
read and a 6 s ffmpeg sample. The ffmpeg pass now runs with -progress pipe:1,
and the last out_time_us it printed says how many seconds were decoded.

Every progress fixture is real output captured from ffmpeg 8.1.2 in the
Dispatcharr container, decoding a synthetic lavfi clip piped in from a second
ffmpeg (no network, no provider connection):
  full   10 s of input, -t 6: out_time 6.0 s, exit 0, progress=end
  eof    3 s of input, -t 6: out_time 3.0 s, exit 0 (a clean exit)
  stall  8 s of input then an open pipe with no data, -t 12, killed at 16 s:
         out_time stuck at 8.016 s, progress=continue repeated

The result is report-only. It must never change a stream's status.
"""
import json
import subprocess


def _block(frame, out_us, progress, fps="0.00", speed="1.00x"):
    if out_us is None:
        t_us = t_ms = t = "N/A"
    else:
        t_us = t_ms = str(out_us)
        secs = out_us / 1000000.0
        t = "00:00:%09.6f" % secs
    return (
        f"frame={frame}\nfps={fps}\nstream_0_0_q=-0.0\nbitrate=N/A\ntotal_size=N/A\n"
        f"out_time_us={t_us}\nout_time_ms={t_ms}\nout_time={t}\n"
        f"dup_frames=0\ndrop_frames=0\nspeed={speed}\nprogress={progress}\n"
    )


_FULL = _block(167, 5568000, "continue", speed="11.1x") + _block(180, 6000000, "end")
_EOF = _block(90, 3000000, "end")
_STALL = (_block(167, 5568000, "continue", speed="11.1x")
          + _block(182, 6096000, "continue", fps="181.96", speed="6.09x")
          + _block(240, 8016000, "continue") * 3)
_NOT_STARTED = _block(0, None, "continue")

_SETTINGS = {
    "ffmpeg_path": "/usr/local/bin/ffmpeg",
    "black_screen_sample_seconds": 6,
    "black_screen_min_black_seconds": 3,
    "black_screen_ffmpeg_timeout": 20,
    "frozen_video_min_seconds": 4,
    "silent_audio_max_db": -70,
}


class _Completed:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def _ffmpeg(stdout="", stderr="", returncode=0, capture=None):
    def _run(cmd, *a, **k):
        if capture is not None:
            capture.append(cmd)
        return _Completed(stdout=stdout, stderr=stderr, returncode=returncode)
    return _run


def _analyze(plugin, logger, settings=None, **kw):
    return plugin._analyze_stream_content("http://x/1.ts", 10, settings or _SETTINGS, logger, **kw)


def _probe():
    return {"streams": [
        {"codec_type": "video", "index": 0, "width": 1920, "height": 1080,
         "r_frame_rate": "30/1", "codec_name": "h264", "pix_fmt": "yuv420p"},
        {"codec_type": "audio", "index": 1, "codec_name": "aac", "sample_rate": "48000", "channels": 2},
    ], "format": {"format_name": "mpegts"}}


def _dual(stdout="", stderr="", returncode=0, calls=None):
    def _run(cmd, *a, **k):
        if any("detect" in str(p) for p in cmd):
            if calls is not None:
                calls.append(cmd)
            return _Completed(stdout=stdout, stderr=stderr, returncode=returncode)
        return _Completed(stdout=json.dumps(_probe()), returncode=0)
    return _run


def _check(plugin, settings, logger):
    stream = {"stream_url": "http://x/1.ts", "channel_name": "T", "stream_id": 1}
    merged = {"probe_timeout": 1, "ffprobe_analysis_duration": 1}
    merged.update(_SETTINGS)
    merged.update(settings)
    return plugin.check_stream(stream, 1, 0, logger, skip_retries=True, settings=merged)


ON = {"black_screen_detection": True}


# ---- _parse_progress_seconds --------------------------------------------

def test_full_read_reports_the_sample_length(pmod):
    assert pmod.Plugin._parse_progress_seconds(_FULL) == 6.0


def test_the_last_value_wins_when_the_input_stops(pmod):
    assert pmod.Plugin._parse_progress_seconds(_STALL) == 8.016


def test_not_available_values_are_not_a_measurement(pmod):
    assert pmod.Plugin._parse_progress_seconds(_NOT_STARTED) is None


def test_empty_output_is_unknown(pmod):
    assert pmod.Plugin._parse_progress_seconds("") is None
    assert pmod.Plugin._parse_progress_seconds(None) is None


def test_bytes_from_a_killed_process_are_read(pmod):
    """subprocess.TimeoutExpired carries captured output as bytes even with text=True."""
    assert pmod.Plugin._parse_progress_seconds(_STALL.encode()) == 8.016


def test_a_value_after_not_available_still_counts(pmod):
    assert pmod.Plugin._parse_progress_seconds(_NOT_STARTED + _EOF) == 3.0


# ---- _analyze_stream_content --------------------------------------------

def test_progress_is_requested_on_stdout(plugin, pmod, monkeypatch, quiet_logger):
    seen = []
    monkeypatch.setattr(pmod.subprocess, "run", _ffmpeg(_FULL, capture=seen))
    _analyze(plugin, quiet_logger)
    cmd = seen[0]
    i = cmd.index("-progress")
    assert cmd[i + 1] == "pipe:1"
    assert cmd[-3:] == ["-f", "null", "-"]


def test_still_one_decode_pass(plugin, pmod, monkeypatch, quiet_logger):
    seen = []
    monkeypatch.setattr(pmod.subprocess, "run", _ffmpeg(_FULL, capture=seen))
    _analyze(plugin, quiet_logger, want_freeze=True, want_audio=True, want_captions=True)
    assert len(seen) == 1


def test_full_read_is_not_stalled(plugin, pmod, monkeypatch, quiet_logger):
    monkeypatch.setattr(pmod.subprocess, "run", _ffmpeg(_FULL))
    v = _analyze(plugin, quiet_logger)
    assert v["seconds_received"] == 6.0
    assert v["stalled"] is False


def test_input_that_ends_early_with_a_clean_exit_is_stalled(plugin, pmod, monkeypatch, quiet_logger):
    """Measured: ffmpeg exits 0 when the input ends before -t, so the exit code cannot tell."""
    monkeypatch.setattr(pmod.subprocess, "run", _ffmpeg(_EOF, returncode=0))
    v = _analyze(plugin, quiet_logger)
    assert v["seconds_received"] == 3.0
    assert v["stalled"] is True


def test_a_killed_pass_reports_what_it_received(plugin, pmod, monkeypatch, quiet_logger):
    def _boom(cmd, *a, **k):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=20, output=_STALL.encode())
    monkeypatch.setattr(pmod.subprocess, "run", _boom)
    v = _analyze(plugin, quiet_logger, settings=dict(_SETTINGS, black_screen_sample_seconds=12),
                 want_freeze=True, want_audio=True)
    assert v["seconds_received"] == 8.016
    assert v["stalled"] is True
    # The other verdicts keep their fail-open behaviour on a timeout.
    assert v["black"] is None and v["frozen"] is None and v["audio_db"] is None


def test_a_killed_pass_with_no_output_is_unknown(plugin, pmod, monkeypatch, quiet_logger):
    def _boom(cmd, *a, **k):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=20)
    monkeypatch.setattr(pmod.subprocess, "run", _boom)
    v = _analyze(plugin, quiet_logger)
    assert v["seconds_received"] is None
    assert v["stalled"] is None


def test_no_progress_output_is_unknown(plugin, pmod, monkeypatch, quiet_logger):
    monkeypatch.setattr(pmod.subprocess, "run", _ffmpeg("", returncode=1))
    v = _analyze(plugin, quiet_logger)
    assert v["seconds_received"] is None
    assert v["stalled"] is None


def test_a_short_shortfall_is_within_the_margin(plugin, pmod, monkeypatch, quiet_logger):
    monkeypatch.setattr(pmod.subprocess, "run", _ffmpeg(_block(170, 5400000, "end")))
    assert _analyze(plugin, quiet_logger)["stalled"] is False


def test_a_shortfall_past_the_margin_is_stalled(plugin, pmod, monkeypatch, quiet_logger):
    monkeypatch.setattr(pmod.subprocess, "run", _ffmpeg(_block(140, 4900000, "end")))
    assert _analyze(plugin, quiet_logger)["stalled"] is True


def test_unusable_sample_setting_falls_back_to_the_default(plugin, pmod, monkeypatch, quiet_logger):
    monkeypatch.setattr(pmod.subprocess, "run", _ffmpeg(_FULL))
    v = _analyze(plugin, quiet_logger, settings=dict(_SETTINGS, black_screen_sample_seconds="abc"))
    assert v["stalled"] is False


# ---- check_stream -------------------------------------------------------

def test_stalled_stream_stays_alive_and_is_reported(plugin, pmod, monkeypatch, quiet_logger):
    monkeypatch.setattr(pmod.subprocess, "run", _dual(stdout=_EOF))
    r = _check(plugin, ON, quiet_logger)
    assert r["status"] == "Alive"
    assert r["error_type"] == "N/A"
    assert r["ffprobe_data"]["stalled"] == "Yes"
    assert r["ffprobe_data"]["content_seconds_received"] == 3.0


def test_full_read_reports_no(plugin, pmod, monkeypatch, quiet_logger):
    monkeypatch.setattr(pmod.subprocess, "run", _dual(stdout=_FULL))
    r = _check(plugin, ON, quiet_logger)
    assert r["status"] == "Alive"
    assert r["ffprobe_data"]["stalled"] == "No"
    assert r["ffprobe_data"]["content_seconds_received"] == 6.0


def test_unmeasured_stream_leaves_the_columns_blank(plugin, pmod, monkeypatch, quiet_logger):
    monkeypatch.setattr(pmod.subprocess, "run", _dual(stdout="", returncode=1))
    r = _check(plugin, ON, quiet_logger)
    assert "stalled" not in r["ffprobe_data"]
    assert "content_seconds_received" not in r["ffprobe_data"]


def test_a_dead_result_still_carries_the_stall_columns(plugin, pmod, monkeypatch, quiet_logger):
    black = "[Parsed_blackdetect_0 @ 0x7bcf94003700] black_start:0 black_end:4 black_duration:4\n"
    monkeypatch.setattr(pmod.subprocess, "run", _dual(stdout=_EOF, stderr=black))
    r = _check(plugin, ON, quiet_logger)
    assert r["error_type"] == "Black Screen"
    assert r["ffprobe_data"]["stalled"] == "Yes"


def test_no_content_detector_means_no_decode_pass(plugin, pmod, monkeypatch, quiet_logger):
    calls = []
    monkeypatch.setattr(pmod.subprocess, "run", _dual(stdout=_EOF, calls=calls))
    r = _check(plugin, {}, quiet_logger)
    assert calls == []
    assert "stalled" not in r["ffprobe_data"]


def test_result_is_not_written_to_dispatcharr_stream_stats(plugin, pmod, monkeypatch, quiet_logger):
    monkeypatch.setattr(pmod.subprocess, "run", _dual(stdout=_EOF))
    r = _check(plugin, ON, quiet_logger)
    assert "stalled" not in r["dispatcharr_metadata"]
    assert "content_seconds_received" not in r["dispatcharr_metadata"]


def test_csv_columns_include_the_stall_fields(plugin, pmod, monkeypatch, quiet_logger):
    monkeypatch.setattr(pmod.subprocess, "run", _dual(stdout=_EOF))
    r = _check(plugin, ON, quiet_logger)
    flat = dict(r)
    for k, v in r["ffprobe_data"].items():
        flat[f"ffprobe_{k}"] = v
    cols = pmod.Plugin._compute_csv_fieldnames([flat])
    assert "ffprobe_stalled" in cols
    assert "ffprobe_content_seconds_received" in cols
