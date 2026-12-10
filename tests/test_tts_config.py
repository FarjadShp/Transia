"""Per-profile speech settings, defaults and secrets."""
import json

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.test_app import make_app  # noqa: E402
from transia.tts import config as tc  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_defaults_are_safe_and_everything_is_off():
    c = tc.normalize(None)
    assert (c["enabled"], c["auto_read"], c["read_only"], c["engine"]) == (False, False, False, "")
    assert tc.normalize("garbage") == c and tc.normalize({"enabled": "x", "volume": 9999, "queue_mode": "nope"})["volume"] == 100
    assert tc.normalize({"queue_mode": "nope"})["queue_mode"] == "replace"


def test_old_profiles_without_tts_data_keep_working(tmp_path, qapp):
    app, *_ = make_app(tmp_path, qapp)
    app.create_profile("Old Game")
    assert app.speech.config.get()["enabled"] is False and app.speech.subtitles_suppressed() is False
    assert "tts" not in app.profiles.data()                      # reading never writes
    app.shutdown()


def test_settings_are_stored_per_profile_and_follow_the_switch(tmp_path, qapp):
    app, *_ = make_app(tmp_path, qapp)
    app.speech.set_option("enabled", True)
    app.speech.set_option("engine", "espeak")
    app.speech.config.set_engine("espeak", "rate", 20)
    app.create_profile("Zelda")                                   # new profile becomes active: starts at the safe defaults
    assert app.speech.cfg()["enabled"] is False and app.speech.cfg()["engine"] == ""
    app.speech.set_option("read_only", True)
    app.speech.set_option("engine", "edge")
    app.profiles.set_active("")                                   # back to the default profile: ITS values return
    assert app.speech.cfg()["enabled"] is True and app.speech.cfg()["engine"] == "espeak" and app.speech.cfg()["read_only"] is False
    assert app.speech.config.engine("espeak")["rate"] == 20
    app.profiles.set_active("Zelda")
    assert app.speech.cfg()["read_only"] is True and app.speech.config.engine("espeak")["rate"] == 0
    app.shutdown()


def test_profile_delete_removes_its_speech_settings_and_reload_survives(tmp_path, qapp):
    app, *_ = make_app(tmp_path, qapp)
    app.create_profile("Temp")
    app.speech.set_option("enabled", True)
    app.delete_profile("Temp")
    assert "Temp" not in (app.settings.get("profile_data") or {})
    app.shutdown()
    app2, *_ = make_app(tmp_path, qapp)
    assert app2.speech.cfg()["enabled"] is False
    app2.shutdown()


def test_api_keys_never_land_in_settings_or_profiles(tmp_path, qapp):
    app, *_ = make_app(tmp_path, qapp)
    app.secrets.set("tts_openai", "sk-SECRET-123")
    app.speech.set_option("engine", "openai")
    app.create_profile("B")
    app.speech.set_option("engine", "openai")
    for f in tmp_path.rglob("settings.json"):
        assert "sk-SECRET-123" not in f.read_text(encoding="utf-8")
    assert app.secrets.get("tts_openai") == "sk-SECRET-123"        # same key serves every profile; nothing was copied
    app.shutdown()
    assert "sk-SECRET-123" not in json.dumps(json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")))


def test_new_settings_do_not_touch_existing_ones(tmp_path, qapp):
    app, *_ = make_app(tmp_path, qapp)
    before = {k: v for k, v in app.settings.data.items() if k not in ("profile_data",)}
    app.speech.set_option("enabled", True)
    app.speech.set_option("auto_read", True)
    after = {k: v for k, v in app.settings.data.items() if k not in ("profile_data",)}
    assert before == after
    app.shutdown()
