import json
import os
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QWidget  # noqa: E402

from tests.test_app import make_app, pump_until  # noqa: E402
from transia.core.regions import region_from_pixels  # noqa: E402
from transia.overlay.render import load_fonts  # noqa: E402
from transia.ui.kit import HotkeyEdit, QSS, key_event_to_text  # noqa: E402
from transia.ui.main_window import MainWindow  # noqa: E402
from transia.ui.pages_a import EnginesPage, HomePage, RegionsPage  # noqa: E402
from transia.ui.pages_b import AppearancePage, GeneralPage, PromptsPage, TMPage  # noqa: E402
from transia.ui.pages_c import AboutPage, ProfilesPage  # noqa: E402

IDX = {0: HomePage, 1: EnginesPage, 2: RegionsPage, 3: TMPage, 4: AppearancePage, 5: PromptsPage, 7: GeneralPage}

OUT = Path(os.environ.get("TRANSIA_SHOTS", "/tmp/transia_shots"))


@pytest.fixture(scope="module")
def qapp():
    a = QApplication.instance() or QApplication([])
    a.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    load_fonts()
    a.setStyleSheet(QSS)
    return a


@pytest.fixture()
def win(tmp_path, qapp):
    core, cap, ocr, api = make_app(tmp_path, qapp)
    w = MainWindow(core, with_tray=False)
    w.show()
    yield w, core, tmp_path
    w.close()
    core.shutdown()


def test_all_pages_build_render_and_screenshots(win):
    w, core, _ = win
    OUT.mkdir(exist_ok=True)
    assert w.nav.count() == 8 and len(w.pages) == 10          # 0.3.0: menu list = 8; General settings + About are the two round buttons
    for i in range(len(w.pages)):
        w.show_page(i)
        QTest.qWait(30)
        w.grab().save(str(OUT / f"page{i}.png"))
        assert w.stack.currentIndex() == i


def test_home_reflects_state_and_buttons(win):
    w, core, _ = win
    home = w.page(IDX[0])
    home.refresh()
    assert home.state.text() == "غیرفعال" and "Gemini" in home.vals["engine"].text()
    assert home.vals["regions"].text() == "0 از 0"
    core.regions.add(region_from_pixels((100, 100, 400, 100), core._monitors(), "r"))
    home.refresh()
    assert home.vals["regions"].text() == "1 از 1"
    core.api_ok, core.api_message = True, "متصل ✓"
    home.refresh()
    assert "متصل" in home.vals["api"].text()


def test_engines_page_saves_keys_securely_and_settings(win):
    w, core, tmp = win
    p = w.page(IDX[1])
    p.combo.setCurrentIndex(p.combo.findData("openai"))
    assert core.settings.get("general.engine") == "openai"
    p.oa_key.setText("sk-test-123")
    p.oa_key.editingFinished.emit()
    assert core.secrets.get("openai") == "sk-test-123" and p.oa_key.text() == ""
    assert "sk-test-123" not in (tmp / "settings.json").read_text(encoding="utf-8")        # never in plain settings
    assert core.current_engine().api_key == "sk-test-123"
    p.oa_model.setCurrentText("my-model")
    p.oa_model.lineEdit().editingFinished.emit()
    assert core.settings.get("engines.openai.model") == "my-model"
    p.oa_params.setText('{"max_completion_tokens": 300}')
    p.oa_params.editingFinished.emit()
    assert core.settings.get("engines.openai.params") == {"max_completion_tokens": 300}
    p.oa_params.setText("{broken")
    p.oa_params.editingFinished.emit()
    assert core.settings.get("engines.openai.params") == {"max_completion_tokens": 300} and p.oa_params.property("state") == "err"
    p.combo.setCurrentIndex(p.combo.findData("local_ai"))
    p.la_model.setCurrentText("qwen3:8b"); p.la_model.lineEdit().editingFinished.emit()
    assert core.current_engine().model == "qwen3:8b"
    p.offline.setChecked(True)
    assert core.service.offline_only
    p.tgt.setCurrentIndex(p.tgt.findData("fa"))
    p.src.setCurrentIndex(p.src.findData("ja"))
    assert core.service.src_lang == "ja"
    p.combo.setCurrentIndex(p.combo.findData("google_free"))
    assert core.current_engine() is None                                                   # not opted in
    p.enable_google_free.setChecked(True)
    assert core.current_engine().unofficial
    p.conc_google_free.setValue(1)
    p.gap_google_free.setValue(250)
    assert core.current_engine().gate.max_concurrent == 1 and core.current_engine().gate.min_interval == 0.25
    p.combo.setCurrentIndex(p.combo.findData("yandex_free"))
    assert core.current_engine() is None                                                   # Yandex needs the same opt-in
    p.enable_yandex_free.setChecked(True)
    assert core.current_engine().id == "yandex_free" and core.current_engine().unofficial


def test_engine_check_button_reports_result(win):
    w, core, _ = win
    p = w.page(IDX[1])
    p.combo.setCurrentIndex(p.combo.findData("local_ai"))
    core.current_engine = lambda: type("E", (), {"check": lambda self: "سلام"})()
    p._test()
    assert pump_until(lambda: core.api_ok is True)
    QTest.qWait(30)
    assert "سلام" in p.result.text()
    core.current_engine = lambda: None
    p._test()
    assert pump_until(lambda: core.api_ok is False)


def test_regions_page_lists_toggles_renames_edits_deletes(win, monkeypatch):
    w, core, _ = win
    w.show_page(IDX[2])
    p = w.page(IDX[2])
    core._on_selected((200, 300, 800, 120))
    assert p.table.rowCount() == 1 and "800" in p.table.item(0, 3).text()
    rid = core.regions.all()[0].id
    p.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert core.regions.all()[0].enabled is False and not core.regions.enabled()
    p.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    p.table.setCurrentCell(0, 0)
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("زیرنویس اصلی", True)))
    p._rename()
    assert core.regions.all()[0].name == "زیرنویس اصلی"
    p._edit()                                                                                # opens the selector for this region
    assert core.selector.active
    core.selector._wins[0].model.set_rect(10, 10, 300, 100)
    core.selector._wins[0]._commit()
    regs = core.regions.all()
    assert len(regs) == 1 and regs[0].id == rid and regs[0].name == "زیرنویس اصلی" and regs[0].w < 0.4
    p.table.setCurrentCell(0, 0)
    p._delete()
    assert core.regions.all() == []
    p.mode.setCurrentIndex(p.mode.findData("screen"))
    assert core.settings.get("capture.mode") == "screen"
    p.win.setCurrentText("My Game")
    p.win.lineEdit().editingFinished.emit()
    assert core.settings.get("capture.window_title") == "My Game"
    QTest.qWait(300)                                                                           # debounced, applied once
    assert core.capture.configured == ("screen", "My Game", "")


def test_appearance_controls_apply_live_to_the_overlay(win):
    w, core, _ = win
    p = w.page(IDX[4])
    from transia.core.service import BlockResult, SentenceResult
    core.overlay.show("r1", BlockResult("JASON", [SentenceResult("x", "کجا داری می‌ری؟", "engine")]), (400, 800, 1000, 100))
    assert pump_until(lambda: "r1" in core.overlay.windows)
    h0 = core.overlay.windows["r1"]._img.height()
    p.size.s.setValue(p.size.s.value() + 30)
    assert core.settings.get("style.size") > 28 and core.overlay.windows["r1"]._img.height() > h0
    p.bg_on.setChecked(True)
    p.bg_op.set_value(0.8); p.bg_op.changed.emit(0.8)
    assert core.settings.get("style.background.opacity") == 0.8
    p.ol_w.set_value(6); p.ol_w.changed.emit(6)
    p.color.set_color("#ffcc00"); p.color.changed.emit("#ffcc00")
    assert core.settings.get("style.text_color") == "#ffcc00"
    p.pos.setCurrentIndex(p.pos.findData("below"))
    assert core.overlay.style.position == "below"
    p.sp_on.setChecked(False)
    assert core.colors.enabled is False
    p.excl.setChecked(False)
    assert core.settings.get("overlay.exclude_from_capture") is False
    p._show_on_screen()
    assert pump_until(lambda: "once_preview" in core.overlay.windows)
    assert not p.preview.pixmap().isNull()


def test_speaker_colors_table(win, monkeypatch):
    w, core, _ = win
    w.show_page(IDX[4])
    p = w.page(IDX[4])
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("Lucia", True)))
    p._sp_add()
    assert "Lucia" in core.settings.get("speakers.colors") and p.sp_table.rowCount() == 1
    p._sp_set("Lucia", "#ff0000")
    assert core.colors.color_for("lucia") == "#ff0000"
    p.sp_table.setCurrentCell(0, 0)
    p._sp_remove()
    assert core.settings.get("speakers.colors") == {}


def test_prompts_page_crud_and_assignment(win, monkeypatch):
    w, core, _ = win
    p = w.page(IDX[5])
    assert p.list.count() == 1 and p.editor.isReadOnly() and not p.b_save.isEnabled()
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("لحن رسمی", True)))
    p._new()
    assert p.list.count() == 2 and not p.editor.isReadOnly()
    p.editor.setPlainText("Translate {source_language} to {target_language} formally.")
    p._save()
    pid = p._current_id()
    assert "formally" in core.prompts.prompts[pid].text
    p.engine_pick.setCurrentIndex(p.engine_pick.findData("gemini"))
    p.engine_prompt.setCurrentIndex(p.engine_prompt.findData(pid))
    p._set_engine()
    core.settings.set("general.engine", "gemini", save=False)
    assert "formally" in core._translate_kwargs()["style_prompt"]
    core.settings.set("general.game", "Zelda", save=False)
    p.reload()
    p.game_prompt.setCurrentIndex(p.game_prompt.findData("default"))
    p._set_game()
    assert core.prompts.by_game["Zelda"] == "default" and "formally" not in core._translate_kwargs()["style_prompt"]
    p._delete()
    assert p.list.count() == 1 and "gemini" not in core.prompts.by_engine


def idle(p):
    assert pump_until(lambda: not p.busy, 5), "translation-memory page stayed busy"


def test_tm_page_search_edit_delete_export_import(win, monkeypatch, tmp_path):
    w, core, _ = win
    w.show_page(IDX[3])
    p = w.page(IDX[3])
    tm = core.service.write_tm
    for i in range(5):
        tm.put(f"Line number {i}", f"خط شماره {i}", "en", "fa", engine="gemini", model="m")
    p.reload_banks(); idle(p)
    assert p.table.rowCount() == 5 and "5" in p.count.text()
    p.search.setText("number 3")
    p._debounce.stop(); p._reset(); idle(p)
    assert p.table.rowCount() == 1
    p.search.setText("")
    p._debounce.stop(); p._reset(); idle(p)
    p.table.item(0, 1).setText("ترجمه‌ی دستی")
    idle(p)
    assert tm.search("دستی")[0].manual is True and "ویرایش" in p.msg.text()
    p.table.setCurrentCell(0, 0)
    p._delete(); idle(p)
    assert tm.count() == 4
    out = tmp_path / "bank.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(out), "")))
    p._export("json")
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "transia-tm"
    tm.clear()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(out), "")))
    p._import(); idle(p)
    assert tm.count() == 4 and "جدید: 4" in p.msg.text()
    p._import(); idle(p)
    assert "تکراری (رد شد): 4" in p.msg.text() and tm.count() == 4
    bad = tmp_path / "bad.json"
    bad.write_text("nope")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(bad), "")))
    p._import()
    assert "ناموفق" in p.msg.text() and tm.count() == 4


def key(widget, k, mods=Qt.KeyboardModifier.NoModifier):
    widget.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, k, mods))


def test_hotkey_capture_and_conversion():
    ctrl_alt = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
    assert key_event_to_text(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_T, ctrl_alt)) == "Ctrl+Alt+T"
    assert key_event_to_text(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F9, Qt.KeyboardModifier.NoModifier)) == "F9"
    assert key_event_to_text(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Control, Qt.KeyboardModifier.ControlModifier)) is None
    e = HotkeyEdit("")
    key(e, Qt.Key.Key_A)                                                           # bare letter: refused
    assert e.text() == "" and e.property("state") == "err"
    got = []
    e.committed.connect(got.append)
    key(e, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert e.text() == "Ctrl+Shift+K" and got == ["Ctrl+Shift+K"] and not e.property("state")


def test_hotkeys_page_conflict_and_apply(win):
    w, core, _ = win
    p = w.page(IDX[7]).shortcuts                                              # 0.3.0: shortcuts live in the general settings
    p.edits["pause"].setText("Ctrl+Alt+T")                                          # duplicates toggle_live
    p._mark_dirty()
    assert not p.apply_btn.isEnabled() and "تداخل" in p.status["pause"].text()
    p.edits["pause"].setText("Ctrl+Alt+Y")
    p._mark_dirty()
    assert p.apply_btn.isEnabled()
    p.apply()
    assert core.settings.get("hotkeys.pause") == "Ctrl+Alt+Y"
    assert "فعال شد" in p.summary.text() and p.status["pause"].text() == "فعال ✓"


def test_general_page_applies_values(win):
    w, core, _ = win
    p = w.page(IDX[7])
    p.interval.setValue(450)
    assert core.runner.poll_s == 0.45
    p.gap.setValue(220)
    assert core.runner.min_gap_s == 0.22
    p.hold.setValue(1200)
    assert core.runner.hold_s == 1.2
    p.tray.setChecked(False)
    assert core.settings.get("general.minimize_to_tray") is False
    p.provider.setCurrentIndex(p.provider.findData("cpu"))
    assert core.settings.get("ocr.provider") == "cpu"
    assert core.settings.get("general.once_auto_confirm") is True
    p.once_auto.setChecked(False)
    assert core.settings.get("general.once_auto_confirm") is False
    assert not hasattr(p, "game")                                              # the game selector lives in Profiles/Home only


def test_close_without_tray_quits_and_shuts_down(tmp_path, qapp):
    core, *_ = make_app(tmp_path, qapp)
    w = MainWindow(core, with_tray=False)
    w.show()
    called = []
    core.shutdown = lambda: called.append(1)
    w.close()
    assert called == [1]


def test_every_page_fits_a_small_window_without_horizontal_clipping(win):
    """Regression: on a laptop (e.g. 125% scaling) the window is ~800x560 logical px. Pages used to need 850 px,
    so options were cut off unless the window was maximised."""
    w, core, _ = win
    w.resize(800, 560)
    QTest.qWait(30)
    for i in range(len(w.pages)):
        w.show_page(i)
        QTest.qWait(20)
        viewport = w.stack.currentWidget().viewport().width()
        need = w.pages[i].minimumSizeHint().width()
        assert need <= viewport, f"page {i} needs {need}px but only {viewport}px are available"
        assert w.stack.currentWidget().verticalScrollBar() is not None          # taller content scrolls vertically


def test_window_default_size_follows_the_screen(tmp_path, qapp):
    core, *_ = make_app(tmp_path, qapp)
    w = MainWindow(core, with_tray=False)
    avail = qapp.primaryScreen().availableGeometry()
    assert w.width() <= avail.width() and w.height() <= avail.height()
    w.close()


def test_side_margin_is_the_same_whether_or_not_the_page_scrolls(win):
    """Regression: on pages that fit, the text sat right against the wall of the side menu because the scrollbar's space
    was only reserved on pages that scroll. The gutter is now always reserved."""
    w, core, _ = win
    w.resize(1000, 900)                                            # tall window: short pages do not need to scroll
    QTest.qWait(30)
    gutters, scrolls = set(), []
    for i in range(len(w.pages)):
        w.show_page(i)
        QTest.qWait(20)
        sc = w.stack.currentWidget()
        bar = sc.verticalScrollBar()
        scrolls.append(bar.maximum() > 0)
        gutters.add(sc.width() - sc.viewport().width())            # width taken by the scrollbar
        cards = [c for c in w.pages[i].findChildren(QWidget) if c.objectName() == "card" and c.isVisible() and c.width() > 80]
        left_gap = min(c.mapTo(sc.viewport(), c.rect().topLeft()).x() for c in cards)
        right_gap = sc.viewport().width() - max(c.mapTo(sc.viewport(), c.rect().topRight()).x() for c in cards)
        assert min(left_gap, right_gap) >= 24, (i, left_gap, right_gap)
    assert any(scrolls) and not all(scrolls)                       # the test really covered both kinds of page
    assert len(gutters) == 1 and gutters.pop() > 8                 # identical reserved gutter everywhere
