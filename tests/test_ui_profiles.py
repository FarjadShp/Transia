"""The 14 improvements: profiles (delete, quick switch, own regions), prompts for AI engines only, TM pager/refresh/reset,
ignore words, wheel guard, +/- buttons, neutral texts, About page, separator toggle, one-shot auto-confirm."""
import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication, QDoubleSpinBox, QInputDialog, QLabel, QScrollArea,  # noqa: E402
                               QSpinBox, QVBoxLayout, QWidget, QComboBox)

import transia.ui.kit as kit  # noqa: E402
import transia.ui.pages_b as pages_b  # noqa: E402
import transia.ui.pages_c as pages_c  # noqa: E402
from tests.test_app import pump_until  # noqa: E402
from tests.test_ui import IDX, idle, qapp, win  # noqa: E402,F401
from transia.core.regions import Monitor, region_from_pixels  # noqa: E402
from transia.overlay.selector import SelectorWindow  # noqa: E402
from transia.ui.pages_a import EnginesPage, HomePage  # noqa: E402
from transia.ui.pages_c import AboutPage, ProfilesPage  # noqa: E402

M0 = Monitor(0, 0, 0, 1920, 1080)


def sub(core, name="sub"):
    return core.regions.add(region_from_pixels((100, 700, 800, 120), core._monitors(), name))


# ---------------- 1 + 12: profiles own their regions; deleting a profile ----------------------------------------------------
def test_profiles_page_create_activate_and_regions_follow_the_profile(win, monkeypatch):
    w, core, _ = win
    w.show_page(ProfilesPage)
    p = w.page(ProfilesPage)
    names = iter(["GTA VI", "God of War"])
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: (next(names), True)))
    p._new()
    assert core.profiles.active() == "GTA VI"
    sub(core, "gta-subtitle")
    p._new()
    assert core.profiles.active() == "God of War" and core.regions.all() == []             # a new game starts clean
    sub(core, "gow-dialogue")
    assert [r.name for r in core.regions.all()] == ["gow-dialogue"]
    core.profiles.set_active("GTA VI")                                                         # regions switch automatically
    assert [r.name for r in core.regions.enabled()] == ["gta-subtitle"]
    assert core.service.write_tm is core.banks.open("GTA VI")                                   # and so does the bank
    assert core.runner._regions() == core.regions.enabled()
    texts = [p.list.item(i).text() for i in range(p.list.count())]
    assert texts[0].startswith("عمومی") and any("GTA VI" in t and "فعال" in t for t in texts)


def test_delete_profile_from_the_page_asks_and_removes_everything(win, monkeypatch):
    w, core, _ = win
    w.show_page(ProfilesPage)
    p = w.page(ProfilesPage)
    core.create_profile("Zelda")
    sub(core)
    core.banks.open("Zelda").put("Hello there", "سلام", "en", "fa")
    p.refresh()
    p.list.setCurrentRow(1)
    assert p._current() == "Zelda" and p.b_del.isEnabled()
    calls = []
    monkeypatch.setattr(pages_c, "choose", lambda *a, **k: (calls.append(a[2]) or None))            # user cancels
    p._delete()
    assert core.profiles.exists("Zelda") and "Hello" not in calls[0] and "1 " in calls[0] or "(1)" in calls[0]
    monkeypatch.setattr(pages_c, "choose", lambda *a, **k: 1)                                      # delete profile, KEEP bank
    p._delete()
    assert not core.profiles.exists("Zelda") and core.profiles.active() == "" and core.regions.all_profiles() == []
    assert "zelda" in core.banks.list_banks()
    core.create_profile("Mario")
    p.refresh(); p.list.setCurrentRow(1)
    monkeypatch.setattr(pages_c, "choose", lambda *a, **k: 0)                                      # delete profile AND bank
    p._delete()
    assert "mario" not in core.banks.list_banks()
    p.list.setCurrentRow(0)
    assert p._current() == "" and not p.b_del.isEnabled()                                          # the default profile cannot be deleted


# ---------------- 2: quick selection on the home page --------------------------------------------------------------------------
def test_home_page_profile_switcher(win, monkeypatch):
    w, core, _ = win
    home = w.page(HomePage)
    core.create_profile("GTA VI", activate=False)
    core.create_profile("God of War", activate=False)
    assert [home.profile.itemText(i) for i in range(home.profile.count())][1:] == ["God of War", "GTA VI"]
    assert home.profile.currentData() == ""
    home.profile.setCurrentIndex(home.profile.findData("GTA VI"))
    home._pick_profile()
    assert core.profiles.active() == "GTA VI" and core.service.write_tm is core.banks.open("GTA VI")
    core.profiles.set_active("God of War")                                                          # changed elsewhere -> combo follows
    assert home.profile.currentData() == "God of War"
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("Mario", True)))
    home._new_profile()
    assert core.profiles.active() == "Mario" and home.profile.currentData() == "Mario"
    assert "0 محدوده" in home.profile_info.text()
    sub(core)
    home.refresh()                                                                                  # (the page also does this every 0.7 s)
    assert "1 محدوده" in home.profile_info.text()


def test_window_target_is_remembered_per_profile(win):
    w, core, _ = win
    core.create_profile("A"); core.create_profile("B")
    core.profiles.set_active("A")
    core.settings.set("capture.window_title", "Game A")
    core.settings.set("capture.window_exe", "a.exe")
    core.profiles.set_active("B")
    assert core.settings.get("capture.window_title") == ""                                          # B has no window yet
    core.settings.set("capture.window_title", "Game B")
    core.profiles.set_active("A")
    assert (core.settings.get("capture.window_title"), core.settings.get("capture.window_exe")) == ("Game A", "a.exe")
    core.profiles.set_active("B")
    assert core.settings.get("capture.window_title") == "Game B"
    QTest.qWait(250)
    assert core.capture.configured[1] == "Game B"


def test_legacy_single_game_setup_is_migrated(tmp_path, qapp):
    from tests.test_app import make_app
    from transia.core.config import Settings
    s = Settings(tmp_path / "settings.json")
    s.set("general.game", "Old Game")
    s.set("capture.window_title", "Old Window")
    s.set("regions", [{"id": "r1", "name": "old", "monitor": 0, "x": .1, "y": .7, "w": .5, "h": .1, "enabled": True,
                       "kind": "persistent", "space": "monitor"}])
    core, *_ = make_app(tmp_path, qapp)
    assert core.profiles.names() == ["Old Game"] and [r.name for r in core.regions.all()] == ["old"]
    assert core.profiles.data()["window_title"] == "Old Window"
    core.shutdown()


# ---------------- 3: prompts only for AI engines ------------------------------------------------------------------------------------
def test_prompt_page_offers_only_engines_that_support_prompts(win):
    w, core, _ = win
    w.show_page(IDX[5])
    p = w.page(IDX[5])
    offered = [p.engine_pick.itemData(i) for i in range(p.engine_pick.count())]
    assert offered == ["gemini", "openai", "local_ai"]                                      # no Google / Yandex
    core.settings.set("general.engine", "google_free", save=False)
    assert not p.banner.isHidden() and "پشتیبانی نمی‌کند" in p.banner_text.text()
    core.settings.set("general.engine", "yandex_free", save=False)
    assert not p.banner.isHidden()
    core.settings.set("general.engine", "gemini", save=False)
    assert p.banner.isHidden()


# ---------------- 4 + 5 + 7: TM pager, reset, refresh ------------------------------------------------------------------------------------
def test_tm_pager_buttons_and_states(win, monkeypatch):
    w, core, _ = win
    monkeypatch.setattr(pages_b.TMPage, "PAGE", 3)
    w.show_page(IDX[3])
    p = w.page(IDX[3])
    for i in range(8):
        core.service.write_tm.put(f"Sentence number {i}", f"جمله {i}", "en", "fa")
    p.reload_banks(); idle(p)
    assert p.table.rowCount() == 3 and p.pages() == 3 and "صفحه‌ی 1 از 3" in p.page_label.text()
    assert not p.b_prev.isEnabled() and p.b_next.isEnabled()                                  # first page: no 'previous'
    first = p.table.item(0, 0).text()
    p._next(); idle(p)
    assert "صفحه‌ی 2 از 3" in p.page_label.text() and p.b_prev.isEnabled() and p.b_next.isEnabled() and p.table.item(0, 0).text() != first
    p._next(); idle(p)
    assert p.table.rowCount() == 2 and not p.b_next.isEnabled() and p.b_prev.isEnabled()      # last page: no 'next'
    p._next(); idle(p)
    assert "صفحه‌ی 3 از 3" in p.page_label.text()                                                # pressing past the end does nothing
    p._prev(); idle(p)
    p._prev(); idle(p)
    assert p.table.item(0, 0).text() == first and not p.b_prev.isEnabled()
    p.search.setText("number 7"); p._debounce.stop(); p._reset(); idle(p)
    assert p.table.rowCount() == 1 and not p.b_prev.isEnabled() and not p.b_next.isEnabled()  # a single page: both disabled


def test_tm_refresh_button_shows_loading_and_picks_up_new_entries(win):
    w, core, _ = win
    w.show_page(IDX[3])
    p = w.page(IDX[3])
    p.reload_banks(); idle(p)
    assert p.table.rowCount() == 0
    core.service.write_tm.put("Brand new sentence", "جمله‌ی کاملاً جدید", "en", "fa")         # e.g. added by live translation meanwhile
    assert p.table.rowCount() == 0                                                            # stale until refreshed ...
    p.b_refresh.click()
    assert p.busy and p.loading.text() == "در حال بارگذاری…" and not p.b_refresh.isEnabled() and not p.table.isEnabled()
    idle(p)
    assert p.table.rowCount() == 1 and p.loading.text() == "" and p.b_refresh.isEnabled() and p.table.isEnabled()


def test_tm_stale_load_is_ignored(win):
    w, core, _ = win
    w.show_page(IDX[3])
    p = w.page(IDX[3])
    core.service.write_tm.put("Only one", "فقط یکی", "en", "fa")
    p._fill(); p._fill(); p._fill()                                                           # three quick requests: only the last counts
    idle(p)
    assert p.table.rowCount() == 1


def test_tm_reset_requires_confirmation(win, monkeypatch):
    w, core, _ = win
    w.show_page(IDX[3])
    p = w.page(IDX[3])
    tm = core.service.write_tm
    for i in range(4):
        tm.put(f"Sentence number {i}", f"جمله {i}", "en", "fa")
    p.reload_banks(); idle(p)
    asked = []
    monkeypatch.setattr(pages_b, "confirm", lambda *a, **k: (asked.append(a[2]) or False))     # user says NO
    p._reset_bank(); idle(p)
    assert tm.count() == 4 and "لغو" in p.msg.text()
    assert "4" in asked[0] and "قابل بازگشت نیست" in asked[0]
    monkeypatch.setattr(pages_b, "confirm", lambda *a, **k: True)                              # user says YES
    p._reset_bank(); idle(p)
    assert tm.count() == 0 and p.table.rowCount() == 0 and "4 جمله پاک شد" in p.msg.text()
    asked.clear()
    monkeypatch.setattr(pages_b, "confirm", lambda *a, **k: (asked.append(1) or True))
    p._reset_bank()
    assert asked == [] and "خالی" in p.msg.text()                                               # nothing to ask when already empty


def test_real_confirm_dialog_defaults_to_cancel(qapp):
    box_calls = {}
    from PySide6.QtWidgets import QMessageBox

    def fake_exec(self):
        box_calls["default"] = self.defaultButton().text()
        box_calls["buttons"] = [b.text() for b in self.buttons()]
        return 0
    orig = QMessageBox.exec
    QMessageBox.exec = fake_exec
    try:
        kit.confirm(None, "t", "x", yes_text="پاک‌سازی کامل")
    finally:
        QMessageBox.exec = orig
    assert box_calls["default"] == "انصراف" and "پاک‌سازی کامل" in box_calls["buttons"]          # Enter can never destroy data


# ---------------- 6: ignore words ------------------------------------------------------------------------------------------------------------
def test_ignore_words_ui_add_remove_clear_and_effect(win, monkeypatch):
    w, core, _ = win
    w.show_page(ProfilesPage)
    p = w.page(ProfilesPage)
    core.create_profile("Zelda")
    p.refresh(); p.list.setCurrentRow(1)
    p.word_in.setText("SKIP, Auto\nQuick Save")
    p._add_words()
    assert [p.words.item(i).text() for i in range(p.words.count())] == ["SKIP", "Auto", "Quick Save"]
    assert "3 مورد" in p.word_msg.text() and p.word_in.text() == ""
    p.word_in.setText("skip")
    p._add_words()
    assert "جدیدی" in p.word_msg.text() and p.words.count() == 3                               # duplicates are not added
    assert core._filter_text("Where are you going?\nSKIP\nAUTO") == "Where are you going?"        # applied to the live text
    p.words.item(0).setSelected(True)
    p._remove_words()
    assert core.profiles.ignore_words("Zelda") == ["Auto", "Quick Save"]
    core.profiles.set_active("")
    assert core._filter_text("Auto SKIP hello") == "Auto SKIP hello"                          # other profiles unaffected
    core.profiles.set_active("Zelda")
    assert core._filter_text("Auto hello") == "hello"
    monkeypatch.setattr(pages_c, "confirm", lambda *a, **k: False)
    p._clear_words()
    assert core.profiles.ignore_words("Zelda")
    monkeypatch.setattr(pages_c, "confirm", lambda *a, **k: True)
    p._clear_words()
    assert core.profiles.ignore_words("Zelda") == [] and not p.b_clear.isEnabled()


# ---------------- 8: wheel only scrolls the page ----------------------------------------------------------------------------------------------
def wheel(widget, delta=-120):
    ev = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, delta), Qt.MouseButton.NoButton,
                     Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, ev)


def test_wheel_never_changes_values_but_still_scrolls_the_page(qapp):
    kit.install_wheel_guard(qapp)
    area = QScrollArea()
    area.setWidgetResizable(True)
    inner = QWidget()
    lay = QVBoxLayout(inner)
    spin, dspin, combo = QSpinBox(), QDoubleSpinBox(), QComboBox()
    spin.setValue(50); dspin.setValue(1.5); combo.addItems(["a", "b", "c"])
    slider = kit.LabeledSlider(0, 10, 1, 5)
    for x in (spin, dspin, combo, slider.s):
        lay.addWidget(x)
    filler = QWidget(); filler.setMinimumHeight(1500); lay.addWidget(filler)
    area.setWidget(inner); area.resize(400, 300); area.show()
    qapp.processEvents()
    bar = area.verticalScrollBar()
    assert bar.maximum() > 0
    for widget in (spin, dspin, combo, slider.s):
        before = bar.value()
        wheel(widget)
        wheel(widget, 120)
        wheel(widget)
        qapp.processEvents()
    assert (spin.value(), dspin.value(), combo.currentIndex(), slider.value()) == (50, 1.5, 0, 5)      # values untouched
    wheel(spin, -240)
    qapp.processEvents()
    assert bar.value() > 0                                                                          # ...while the page scrolled
    spin.setFocus()
    QTest.keyClick(spin, Qt.Key.Key_Up)
    assert spin.value() == 51                                                                       # keyboard / clicks still work


# ---------------- 9: +/- buttons ----------------------------------------------------------------------------------------------------------------------
def test_spin_buttons_have_plus_and_minus_icons(qapp):
    from pathlib import Path
    for name in ("plus", "minus", "plus-hover", "minus-hover", "chevron-down"):
        assert (Path(kit.ICONS) / f"{name}.png").is_file()
    assert f"{kit.ICONS}/plus.png" in kit.QSS and f"{kit.ICONS}/minus.png" in kit.QSS
    assert "QSpinBox::up-arrow" in kit.QSS and "QSpinBox::down-arrow" in kit.QSS


# ---------------- 10: neutral wording ------------------------------------------------------------------------------------------------------------------
def test_no_text_mentions_other_programs_or_a_browser(win):
    w, core, _ = win
    bad = ("Luna", "لونا", "Chrome", "کروم")
    for i in range(w.nav.count()):
        w.show_page(i)
        for widget in w.pages[i].findChildren(QWidget):
            texts = []
            if isinstance(widget, (QLabel, QAbstractButton)):
                texts.append(widget.text())
            if isinstance(widget, QComboBox):
                texts += [widget.itemText(k) for k in range(widget.count())]
            for t in texts:
                assert not any(b in t for b in bad), f"page {i}: {t!r}"
    eng = w.page(EnginesPage)
    for eid in ("google_free", "yandex_free"):
        eng.combo.setCurrentIndex(eng.combo.findData(eid))
        for lab in eng.pages[eid].findChildren(QLabel):
            assert not any(b in lab.text() for b in bad)
    from transia.core.engine_factory import ENGINE_LABELS
    assert not any(b in t for t in ENGINE_LABELS.values() for b in bad)


# ---------------- 11: About ------------------------------------------------------------------------------------------------------------------------------
def test_about_page_content(win):
    w, core, _ = win
    w.show_page(AboutPage)
    p = w.page(AboutPage)
    from transia import APP_NAME, AUTHORS, __version__
    every = "\n".join(l.text() for l in p.findChildren(QLabel))
    assert APP_NAME in every and __version__ in every and "FarjadShp" in every and "Claude" in every
    for must in ("ضبط تصویر", "میانبرها", "اتصال به اینترنت", "DPAPI", "تزریق کد", "PySide6", "RapidOCR", "ONNX Runtime", "OpenCV",
                 "windows-capture", "Apache-2.0", "MIT", "LGPL-3.0", "SIL OFL 1.1", "وزیر"):
        assert must in every, must
    assert "Python" in p.tech_plain() and str(core.dir) in p.tech_plain()
    from PySide6.QtGui import QGuiApplication
    for b in p.findChildren(QAbstractButton):
        if b.text() == "کپی اطلاعات فنی":
            b.click()
    assert APP_NAME in QGuiApplication.clipboard().text()


# ---------------- 13: separator toggle -------------------------------------------------------------------------------------------------------------------
def test_separator_detection_toggle_reaches_the_translation_service(win):
    w, core, _ = win
    p = w.page(IDX[4])
    assert p.sp_sep.isChecked() and core._translate_kwargs()["detect_separator"] is True
    p.sp_sep.setChecked(False)
    assert core.settings.get("speakers.detect_separator") is False and core._translate_kwargs()["detect_separator"] is False


# ---------------- 14: one-shot selection confirms itself ---------------------------------------------------------------------------------------------------
def drag(w, a, b):
    QTest.mousePress(w, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*a))
    w.model.drag(*b)
    QTest.mouseRelease(w, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*b))


def test_one_shot_selection_commits_on_mouse_release_only_when_enabled(qapp):
    def make(auto):
        win = SelectorWindow(M0, np.full((1080, 1920, 3), 60, np.uint8), [], None, auto_commit=auto)
        win.resize(960, 540); win.show(); win.prepare()
        got = []
        win.committed.connect(lambda r, _w: got.append(r))
        return win, got
    win, got = make(True)
    drag(win, (100, 100), (400, 200))
    assert got == [(200, 200, 600, 200)]                                                           # no Enter needed
    win, got = make(True)
    drag(win, (100, 100), (103, 104))                                                              # a stray click is not a region
    assert got == []
    win, got = make(False)
    drag(win, (100, 100), (400, 200))
    assert got == []                                                                               # persistent regions keep Enter (adjustable)
    QTest.keyClick(win, Qt.Key.Key_Return)
    assert got == [(200, 200, 600, 200)]


def test_app_uses_the_setting_for_one_shot_selection(win):
    w, core, _ = win
    core.settings.set("general.once_auto_confirm", True, save=False)
    core.begin_selection("once")
    assert core.selector._wins[0]._auto_commit is True and "رها کردن ماوس" in core.selector._wins[0]._hint
    core.selector._done(None)
    core.settings.set("general.once_auto_confirm", False, save=False)
    core.begin_selection("once")
    assert core.selector._wins[0]._auto_commit is False
    core.selector._done(None)
    core.begin_selection("region")
    assert core.selector._wins[0]._auto_commit is False                                            # never for persistent regions
    core.selector._done(None)
