import time

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.test_hotkeys import FakeApi  # noqa: E402
from tests.test_runner import FakeCapture, FakeOcr, Stub, noise  # noqa: E402
from transia.app import TransiaApp  # noqa: E402
from transia.core.engine_factory import build_engine  # noqa: E402
from transia.core.regions import Monitor, region_from_pixels  # noqa: E402

MON = [Monitor(0, 0, 0, 1920, 1080)]


def pump_until(cond, timeout=5.0):
    """QTest.qWait holds the GIL for its whole duration, starving Python worker threads: poll in short slices."""
    end = time.time() + timeout
    while time.time() < end and not cond():
        QTest.qWait(10)
        time.sleep(0.005)
    return cond()


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class Secrets:
    def __init__(self, **kw): self.d = kw
    def get(self, k): return self.d.get(k, "")


def make_app(tmp_path, qapp, **kw):
    cap, ocr, api = FakeCapture(), FakeOcr(), FakeApi()
    app = TransiaApp(tmp_path, capture=cap, ocr_engine=ocr, hotkey_api_factory=lambda: api, monitors=lambda: MON, **kw)
    app.settings.set("general.ui_language", "fa", save=False)       # the existing assertions are written against the Persian source text
    return app, cap, ocr, api


def test_build_engine_for_every_id(tmp_path):
    from transia.core.config import Settings
    s = Settings(tmp_path / "s.json")
    sec = Secrets(gemini="K1", openai="K2", google_cloud="K3")
    g = build_engine("gemini", s, sec)
    assert g.api_key == "K1" and g.temperature is None and g.thinking == "auto"
    s.set("engines.gemini.send_temperature", True, save=False)
    assert build_engine("gemini", s, sec).temperature == 0.3
    assert build_engine("openai", s, sec).api_key == "K2"
    assert build_engine("google_cloud", s, sec).api_key == "K3"
    assert build_engine("google_free", s, sec) is None                     # unofficial: needs explicit opt-in
    s.set("engines.google_free.enabled", True, save=False)
    assert build_engine("google_free", s, sec).unofficial
    s.set("engines.local_ai.model", "qwen3:8b", save=False)
    local = build_engine("local_ai", s, sec)
    assert local.model == "qwen3:8b" and local.needs_network is False and build_engine("nope", s, sec) is None


def test_hotkeys_registered_on_start_with_defaults(tmp_path, qapp):
    app, *_, api = make_app(tmp_path, qapp)
    time.sleep(0.2)
    assert sorted(h.text for h in api.registered.values()) == sorted(
        ["Ctrl+Alt+T", "Ctrl+Alt+R", "Ctrl+Alt+O", "Ctrl+Alt+H", "Ctrl+Alt+P", "Ctrl+Alt+S"])
    app.shutdown()


def test_full_live_flow_through_the_app(tmp_path, qapp):
    app, cap, ocr, _ = make_app(tmp_path, qapp)
    app.settings.set("general.engine", "local_ai", save=False)
    stub = Stub()
    app.current_engine = lambda: stub
    app.service._engine_getter = lambda: stub
    app.settings.set("ocr.poll_ms", 30, save=False)
    app.runner.poll_s = 0.03
    assert app.start_live() is False                                       # no region yet -> explains why
    app.regions.add(region_from_pixels((100, 100, 400, 100), MON, "r1"))
    cap.frame, ocr.text = noise(1, True), "JASON: Where are you going?"
    shown = []
    app.overlay._show_sig.connect(lambda rid, res, rect, src: shown.append(res.translation))
    assert app.start_live() and app.live
    pump_until(lambda: app.overlay.windows)
    assert "فا:Where are you going?" in shown and app.overlay.windows
    assert app.service.write_tm.count() == 1 and app.service.stats["engine_calls"] == 1
    app.stop_live()
    QTest.qWait(50)
    assert not app.live and not app.overlay.windows
    app.shutdown()


def test_switching_game_switches_bank(tmp_path, qapp):
    app, *_ = make_app(tmp_path, qapp)
    app.service.write_tm.put("Hi there", "سلام", "en", "fa")
    app.settings.set("general.game", "Zelda", save=False)
    assert app.service.write_tm.count() == 0 and app.service.read_tms[0] is not app.banks.open("")
    assert app.service.read_tms[1].count() == 1                           # global bank still readable
    app.settings.set("general.offline_only", True, save=False)
    assert app.service.offline_only
    app.shutdown()


def test_prompt_resolution_reaches_the_service(tmp_path, qapp):
    app, *_ = make_app(tmp_path, qapp)
    p = app.prompts.add("custom", "Translate {source_language} to {target_language} like a pirate.")
    app.prompts.by_game["Zelda"] = p.id
    app.settings.set("general.game", "Zelda", save=False)
    kw = app._translate_kwargs()
    assert "pirate" in kw["style_prompt"] and kw["game"] == "Zelda"
    app.shutdown()


def test_hotkey_actions(tmp_path, qapp):
    app, *_ = make_app(tmp_path, qapp)
    msgs = []
    app.status.connect(msgs.append)
    app.handle_action("toggle_overlay")
    app.handle_action("toggle_overlay")
    assert msgs == ["ترجمه پنهان شد", "ترجمه نمایش داده می‌شود"]
    app.handle_action("pause")                                             # not live: ignored
    app.handle_action("unknown")
    app.shutdown()


def test_region_saved_from_selection_and_once_is_not_persistent(tmp_path, qapp):
    app, cap, ocr, _ = make_app(tmp_path, qapp)
    app._pending_select = "region"
    app._on_selected((200, 300, 800, 120))
    regs = app.regions.all()
    assert len(regs) == 1 and regs[0].space == "monitor"
    app._pending_select = "once"
    cap.frame, ocr.text = noise(1, True), "Press start to continue."
    app.current_engine = lambda: Stub()
    app.service._engine_getter = lambda: Stub()
    app._on_selected((200, 300, 800, 120))
    assert pump_until(lambda: "once" in app.overlay.windows)
    assert len(app.regions.all()) == 1                                     # shown, but nothing persisted
    app.shutdown()


def test_setting_changes_apply_to_runner_live(tmp_path, qapp):
    app, *_ = make_app(tmp_path, qapp)
    app.settings.set("ocr.poll_ms", 250, save=False)
    app.settings.set("ocr.min_gap_ms", 300, save=False)
    app.settings.set("display.hold_ms", 1500, save=False)
    assert app.runner.poll_s == 0.25 and app.runner.min_gap_s == 0.3 and app.runner.hold_s == 1.5
    app.shutdown()
