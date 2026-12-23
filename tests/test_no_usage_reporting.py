"""The plugin sends no usage counts and offers no setting for them.

Removed for the registry audit Dispatcharr/Plugins#722. Dispatcharr keeps a stored setting after
its field is gone, so installs still hold share_usage_counts: that key must never be used again.
"""
import json
import pathlib

PACKAGE = pathlib.Path(__file__).resolve().parent.parent / "iptv_checker"
FORBIDDEN = ("plugin-stats", "plugin_stats", "usage_client", "UsageReporter", "share_usage_counts")


def test_no_reporting_code_is_in_the_package():
    files = [p for p in PACKAGE.rglob("*") if p.suffix in (".py", ".json")]
    assert len(files) > 3, "nothing was scanned"
    hits = [f"{p.name}: {word}" for p in files for word in FORBIDDEN
            if word in p.read_text(encoding="utf-8")]
    assert hits == []


def test_no_usage_setting_is_offered():
    from iptv_checker import settings_form

    flat = json.loads((PACKAGE / "plugin.json").read_text(encoding="utf-8"))["fields"]
    assert flat
    assert "share_usage_counts" not in json.dumps(flat)
    assert "share_usage_counts" not in json.dumps(settings_form.build_form(flat, {}, []))
