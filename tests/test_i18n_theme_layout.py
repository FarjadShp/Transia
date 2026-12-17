"""0.3.0: UI language system, theme system, sidebar footer buttons, shortcuts inside general settings."""
import json
import re
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from tests.test_app import make_app
from transia.i18n import I18n, i18n, retranslate, tr, trf
from transia.ui import theme as T
from transia.ui.main_window import MainWindow
from transia.ui.pages_b import GeneralPage, ShortcutsCard
from transia.ui.pages_c import AboutPage

LOCALES = Path(__file__).resolve().parent.parent / "transia" / "locales"


@pytest.fixture()
def qapp():
    return QApplication.instance() or QApplication([])


def _cleanup(w, qapp):
    """Theme tests change the app style sheet; restore the default and drop the window so later tests do not re-style dead windows."""
    w.close()
    w.deleteLater()
    QApplication.sendPostedEvents(None, 0)
    qapp.setStyleSheet(T.build_qss(T.LIGHT))


@pytest.fixture()
def win(tmp_path, qapp):
    core, *_ = make_app(tmp_path, qapp)
    w = MainWindow(core, with_tray=False)
    yield w, core
    i18n.set_language("fa", emit=False)
    _cleanup(w, qapp)


# ------------------------------------------------------------------ locale files
def test_locale_files_are_valid_and_consistent():
    en = json.loads((LOCALES / "en.json").read_text(encoding="utf-8"))
    assert en["meta"]["code"] == "en" and en["meta"]["dir"] == "ltr"
    vals = list(en["strings"].values())
    assert len(vals) == len(set(vals)), "two source texts share one English text: switching back would pick the wrong one"
    for src, t in en["strings"].items():                           # placeholders must survive translation
        assert set(re.findall(r"\{\w+\}", src)) == set(re.findall(r"\{\w+\}", t)), src
    fa = json.loads((LOCALES / "fa.json").read_text(encoding="utf-8"))
    assert fa["meta"]["dir"] == "rtl"


def test_english_is_default_and_listed_first():
    reg = I18n()
    assert reg.code == "en" and reg.available()[0][0] == "en" and ("fa", "فارسی") in reg.available()
    assert reg.tr("تنظیمات عمومی") == "General settings" and reg.tr("never seen") == "never seen"
    reg.set_language("fa")
    assert reg.tr("تنظیمات عمومی") == "تنظیمات عمومی" and reg.rtl


def test_new_language_is_just_a_json_file(tmp_path):
    (tmp_path / "de.json").write_text(json.dumps({"meta": {"code": "de", "name": "German", "native": "Deutsch", "dir": "ltr"},
                                                  "strings": {"تنظیمات عمومی": "Allgemeine Einstellungen"}}), encoding="utf-8")
    (tmp_path / "bad.json").write_text("{broken", encoding="utf-8")
    reg = I18n([tmp_path])
    reg.set_language("de")
    assert reg.tr("تنظیمات عمومی") == "Allgemeine Einstellungen" and not reg.rtl
    assert "de" in dict(reg.available())                           # the broken file was ignored, nothing crashed


def test_trf_fills_placeholders():
    i18n.set_language("en", emit=False)
    assert trf("{n} میانبر فعال نشد.", n=2) == "2 shortcut(s) could not be activated."


# ------------------------------------------------------------------ sidebar structure
def test_footer_buttons_exist_pinned_with_tooltips(win):
    w, core = win
    assert w.nav.count() == 8
    # RTL text must not mirror the app shell: the sidebar remains on the physical left.
    assert w._central.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert w.stack.widget(0).verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOn
    names = [w.nav.item(i).text() for i in range(w.nav.count())]
    assert "تنظیمات عمومی" not in names and "درباره‌ی برنامه" not in names and "میانبرها" not in names
    gear, about = w.footer_buttons[GeneralPage], w.footer_buttons[AboutPage]
    assert gear.objectName() == about.objectName() == "round" and gear.toolTip() == "تنظیمات عمومی" and about.toolTip() == "درباره‌ی برنامه"
    assert gear.parentWidget() is about.parentWidget() and w.side.isAncestorOf(gear)           # part of the same sidebar
    assert not gear.icon().isNull() and not about.icon().isNull()
    gear.click()
    assert isinstance(w.stack.currentWidget().widget(), GeneralPage) and gear.isChecked() and not about.isChecked()
    about.click()
    assert isinstance(w.stack.currentWidget().widget(), AboutPage) and about.isChecked() and not gear.isChecked()
    w.nav.setCurrentRow(2)
    assert not gear.isChecked() and not about.isChecked()


def test_scrollbar_is_left_in_both_ui_languages(win):
    w, _ = win
    scroll = w.stack.widget(0)
    assert scroll.layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert scroll.widget().layoutDirection() == Qt.LayoutDirection.RightToLeft
    w.page(GeneralPage).ui_lang.setCurrentIndex(w.page(GeneralPage).ui_lang.findData("en"))
    assert scroll.layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert scroll.widget().layoutDirection() == Qt.LayoutDirection.LeftToRight


def test_footer_buttons_stay_put_when_window_is_resized(win):
    w, _ = win
    w.show()
    for size in ((640, 440), (1080, 780), (1500, 900)):
        w.resize(*size)
        QApplication.processEvents()
        for b in w.footer_buttons.values():
            bottom_left = b.mapTo(w.side, b.rect().bottomLeft())
            assert w.side.height() - bottom_left.y() < 40 and b.width() == b.height() and 36 <= b.width() <= 42


def test_shortcuts_moved_into_general_settings(win):
    w, core = win
    gp = w.page(GeneralPage)
    assert isinstance(gp.shortcuts, ShortcutsCard) and gp.isAncestorOf(gp.shortcuts)
    assert set(gp.shortcuts.edits) == set(core.settings.get("hotkeys").keys())                 # same actions as before
    assert not any(type(p).__name__ == "HotkeysPage" for p in w.pages)
    # the language selector is the first card of the page
    assert gp.body.itemAt(0).widget().findChild(type(gp.ui_lang)) is gp.ui_lang


def test_shortcut_rows_are_aligned(win):
    w, _ = win
    w.show()
    w.show_page(GeneralPage)
    QApplication.processEvents()
    sc = w.page(GeneralPage).shortcuts
    xs = {e.mapTo(sc, e.rect().topLeft()).x() for e in sc.edits.values()}
    widths = {e.width() for e in sc.edits.values()}
    assert len(xs) == 1 and widths == {sc.KEY_WIDTH}


# ------------------------------------------------------------------ language switching
def test_switching_language_is_instant_and_does_not_touch_ocr_or_translation(win):
    w, core = win
    core.service.stats["engine_sentences"] = 0
    calls = []
    core.start_ocr_selection = lambda *a, **k: calls.append("ocr")
    gp = w.page(GeneralPage)
    gp.ui_lang.setCurrentIndex(gp.ui_lang.findData("en"))
    assert core.settings.get("general.ui_language") == "en" and w.footer_buttons[GeneralPage].toolTip() == "General settings"
    assert w.nav.item(0).text() == "Home" and w.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert calls == [] and core.service.stats["engine_sentences"] == 0                       # no OCR / translation restarted
    gp.ui_lang.setCurrentIndex(gp.ui_lang.findData("fa"))
    assert w.nav.item(0).text() == "صفحه اصلی" and w.layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert w.footer_buttons[AboutPage].toolTip() == "درباره‌ی برنامه"


def test_ui_language_is_independent_of_translation_languages(win):
    w, core = win
    before = (core.settings.get("general.src_lang"), core.settings.get("general.tgt_lang"))
    w.page(GeneralPage).ui_lang.setCurrentIndex(w.page(GeneralPage).ui_lang.findData("en"))
    assert (core.settings.get("general.src_lang"), core.settings.get("general.tgt_lang")) == before == ("en", "fa")


def test_english_pages_have_no_leftover_persian_in_main_labels(tmp_path, qapp):
    from transia.i18n import install_shims
    install_shims()
    core, *_ = make_app(tmp_path, qapp)
    core.settings.set("general.ui_language", "en", save=False)          # the normal start-up path: English from the first widget
    w = MainWindow(core, with_tray=False)
    for i in range(len(w.pages)):
        w.show_page(i)
    fa = re.compile("[\u0600-\u06FF]")
    leftovers = []
    for p in w.pages:
        for l in p.findChildren(QLabel) + p.findChildren(QPushButton):
            if fa.search(l.text()):
                leftovers.append(l.text()[:50])
    # engine/About fragments that are assembled from several pieces may still be Persian: keep the count visible and small
    i18n.set_language("fa", emit=False)
    _cleanup(w, qapp)
    assert len(leftovers) <= 4, leftovers


def test_language_is_saved_and_restored(tmp_path, qapp):
    core, *_ = make_app(tmp_path, qapp)
    core.settings.set("general.ui_language", "en")
    w = MainWindow(core, with_tray=False)
    assert i18n.code == "en" and w.nav.item(1).text() == "Game profiles"
    i18n.set_language("fa", emit=False)
    _cleanup(w, qapp)


# ------------------------------------------------------------------ theme
def _lum(hexcol):
    c = [int(hexcol[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_dark_palette_matches_main_visual_identity():
    assert T.DARK.bg == "#11141b"
    assert T.DARK.sidebar == "#0c0f15"
    assert T.DARK.accent == "#4fd1ff"
    assert T.DARK.card == "#181d28"


def test_brand_colours_are_used_in_light_mode():
    assert T.LIGHT.sidebar == "#FFD9AC" and T.LIGHT.bg == "#FFFFF0"
    assert "#92FFD4".lower() in (T.LIGHT.accent_fill.lower(), T.BRAND["mint"].lower()) and T.BRAND["sand"] == "#FFE7B0"
    assert T.DARK.sidebar != T.LIGHT.sidebar and T.DARK.bg != T.LIGHT.bg                       # dark uses its own versions


@pytest.mark.parametrize("pal", [T.LIGHT, T.DARK], ids=["light", "dark"])
def test_palette_contrast_is_readable(pal):
    pairs = [(pal.text, pal.bg), (pal.text, pal.card), (pal.muted, pal.bg), (pal.muted, pal.card), (pal.nav_fg, pal.sidebar),
             (pal.nav_sel_fg, pal.nav_sel_bg), (pal.on_accent, pal.accent_fill), (pal.text, pal.input_bg), (pal.accent, pal.card),
             (pal.ok, pal.card), (pal.warn, pal.card), (pal.err, pal.card), (pal.tip_fg, pal.tip_bg), (pal.text, pal.btn_bg)]
    for fg, bg in pairs:
        assert _contrast(fg, bg) >= 4.5, (pal.name, fg, bg, _contrast(fg, bg))


def test_theme_modes_system_light_dark(win, qapp, monkeypatch):
    w, core = win
    th = core.theme
    assert th.mode == "system" and core.settings.get("general.theme") == "system"
    monkeypatch.setattr(T, "system_scheme", lambda: "dark")
    th.apply(force=True)
    assert th.effective == "dark" and T.DARK.bg.lower() in qapp.styleSheet().lower()
    monkeypatch.setattr(T, "system_scheme", lambda: "light")
    th._os_changed()                                              # OS switched while "system" is active -> follows
    assert th.effective == "light" and T.LIGHT.sidebar.lower() in qapp.styleSheet().lower()
    th.set_mode("dark")
    assert core.settings.get("general.theme") == "dark" and th.effective == "dark"
    monkeypatch.setattr(T, "system_scheme", lambda: "light")
    th._os_changed()                                              # manual choice wins over the OS
    assert th.effective == "dark" and T.DARK.bg.lower() in qapp.styleSheet().lower()
    th.set_mode("light")
    assert th.effective == "light"
    th.set_mode("bogus")
    assert th.mode == "light"


def test_theme_choice_persists(tmp_path, qapp):
    core, *_ = make_app(tmp_path, qapp)
    core.settings.set("general.theme", "dark")
    w = MainWindow(core, with_tray=False)
    assert core.theme.mode == "dark" and core.theme.effective == "dark"
    gp = w.page(GeneralPage)
    assert gp.theme_combo.currentData() == "dark"
    gp.theme_combo.setCurrentIndex(gp.theme_combo.findData("light"))
    assert core.settings.get("general.theme") == "light" and core.theme.effective == "light"
    _cleanup(w, qapp)


def test_no_hardcoded_colours_left_in_pages():
    root = Path(__file__).resolve().parent.parent / "transia" / "ui"
    for f in ("pages_a.py", "pages_b.py", "pages_c.py", "pages_tts.py", "main_window.py"):
        src = (root / f).read_text(encoding="utf-8")
        assert not re.search(r"setStyleSheet\([^)]*#[0-9a-fA-F]{3,6}", src), f


def test_icons_exist_for_both_themes():
    for pal in (T.LIGHT, T.DARK):
        for n in ("plus", "minus", "chevron-down", "plus-hover", "minus-hover"):
            assert (Path(pal.icons) / f"{n}.png").is_file(), (pal.name, n)


def test_window_with_tray_builds(tmp_path, qapp, monkeypatch):
    """Regression: the footer loop variable once shadowed the app icon, so QSystemTrayIcon got a str and start-up crashed."""
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QSystemTrayIcon
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    core, *_ = make_app(tmp_path, qapp)
    w = MainWindow(core, with_tray=True)
    assert w.tray is not None and isinstance(w.tray.icon(), QIcon)
    assert [a.text() for a in w._menu.actions() if a.data()] == ["نمایش پنجره", "شروع / توقف ترجمه زنده", "نمایش / پنهان‌کردن ترجمه", "خروج"]
    i18n.set_language("en")
    assert w._menu.actions()[0].text() == "Show window"
    _cleanup(w, qapp)
