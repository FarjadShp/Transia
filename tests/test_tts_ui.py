"""Speech page, About page (update + technology list) and app integration."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QLabel  # noqa: E402

from tests.test_ui import qapp, win  # noqa: E402,F401
from transia import __version__  # noqa: E402
from transia.core.updater import UpdateResult  # noqa: E402
from transia.ui.pages_c import AboutPage  # noqa: E402
from transia.ui.pages_tts import SpeechPage  # noqa: E402


def test_speech_page_exists_and_opening_it_changes_nothing(win):
    w, core, tmp = win
    before = dict(core.settings.data)
    w.show_page(SpeechPage)
    p = w.page(SpeechPage)
    assert not p.enabled.isChecked() and not p.auto.isChecked() and not p.read_only.isChecked() and p.eid() == ""
    assert core.settings.data == before and "tts" not in core.profiles.data()
    assert not (tmp / "tts").exists() and core.speech._worker is None and core.speech._player is None
    assert p.engine.count() == 7


def test_page_edits_are_stored_for_the_active_profile_only(win):
    w, core, _ = win
    p = w.page(SpeechPage)
    p.enabled.setChecked(True)
    p.auto.setChecked(True)
    p.read_only.setChecked(True)
    p.engine.setCurrentIndex(p.engine.findData("espeak"))
    p.rate.set_value(30)
    p.rate.changed.emit(30)
    c = core.speech.cfg()
    assert c["enabled"] and c["auto_read"] and c["read_only"] and c["engine"] == "espeak" and core.speech.config.engine("espeak")["rate"] == 30
    assert core.speech.subtitles_suppressed()
    core.create_profile("Another")
    assert not p.enabled.isChecked() and not p.read_only.isChecked() and p.profile_lab.text().endswith("Another")
    assert not core.speech.subtitles_suppressed()                    # subtitles are back for a profile that did not opt in
    core.profiles.set_active("")
    assert p.enabled.isChecked() and p.engine.currentData() == "espeak" and p.rate.value() == 30


def test_warning_when_both_subtitle_and_voice_are_off(win):
    w, core, _ = win
    p = w.page(SpeechPage)
    p.enabled.setChecked(True)
    p.read_only.setChecked(True)
    p.auto.setChecked(False)
    assert "نمایش داده نمی‌شود" in p.warn.text()


def test_engine_selection_shows_key_field_only_where_needed(win):
    w, core, _ = win
    p = w.page(SpeechPage)
    w.show()
    p.engine.setCurrentIndex(p.engine.findData("openai"))
    assert p.key.isVisibleTo(p) and p.model_row.itemAt(0).widget().isVisibleTo(p)
    p.engine.setCurrentIndex(p.engine.findData("edge"))
    assert not p.key.isVisibleTo(p)
    p.key.setText("sk-test-key")
    p.engine.setCurrentIndex(p.engine.findData("azure"))
    p.key.setText("azure-key")
    p.key.editingFinished.emit()
    assert core.secrets.get("tts_azure") == "azure-key" and p.key.text() == ""
    assert "azure-key" not in str(core.settings.data)


def test_about_has_version_update_card_and_real_library_versions(win):
    w, core, _ = win
    w.show_page(AboutPage)
    p = w.page(AboutPage)
    every = "\n".join(l.text() for l in p.findChildren(QLabel))
    assert __version__ == "0.2.0" and f"نسخه‌ی فعلی: {__version__}" in every
    import importlib.metadata as md
    assert md.version("requests") in every and md.version("numpy") in every and "PySide6" in every
    assert "بخش‌های ساخته‌شده توسط Transia" in every and "استودیوی گفتار" in every and "سرویس‌های خارجی" in every
    assert "RapidOCR" in every                                       # missing here, so it is listed as NOT installed, not as active
    assert any(b.text() == "بررسی به‌روزرسانی" for b in p.findChildren(QAbstractButton))
    assert not p.b_open.isVisibleTo(p) and not p.auto_up.isChecked()


def test_about_update_states(win):
    w, core, _ = win
    p = w.page(AboutPage)
    w.show()
    core.updates.finished.emit(UpdateResult("available", "0.2.0", "0.3.0", message="x"))
    assert p.b_open.isVisibleTo(p) and p.b_open.text() == "مشاهده و دریافت نسخه جدید" and "0.3.0" in p.up_msg.text() and "0.2.0" in p.up_msg.text()
    core.updates.finished.emit(UpdateResult("up_to_date", "0.2.0", "0.2.0"))
    assert not p.b_open.isVisibleTo(p) and "به‌روز" in p.up_msg.text()
    core.updates.finished.emit(UpdateResult("error", "0.2.0", message="اتصال به GitHub برقرار نشد."))
    assert "GitHub" in p.up_msg.text()
    p.auto_up.setChecked(True)
    assert core.settings.get("updates.auto_check") is True


def test_optional_piper_and_edge_are_listed_only_when_installed(win):
    from transia.core import libinfo
    rows, missing = libinfo.collect()
    names = {r.lib.name for r in rows}
    import importlib.util as iu
    assert ("edge-tts" in names) == (iu.find_spec("edge_tts") is not None)
    assert "piper-tts" not in {m.name for m in missing} and "edge-tts" not in {m.name for m in missing}      # optional: never "missing"


def test_update_controls_live_in_the_header_card_next_to_the_title(win):
    w, core, _ = win
    p = w.page(AboutPage)
    cards = p.findChildren(__import__("transia.ui.kit", fromlist=["Card"]).Card)
    head = next(c for c in cards if c.isAncestorOf(p.b_check))
    assert head.isAncestorOf(p.auto_up) and head.isAncestorOf(p.up_msg) and head.isAncestorOf(p.b_open)
    texts = [l.text() for l in head.findChildren(QLabel)]
    assert any("Transia" in t for t in texts) and any(__version__ in t for t in texts)        # title/version are in the same card
    every = "\n".join(l.text() for l in p.findChildren(QLabel))
    assert "نسخه و به‌روزرسانی" not in every                                                      # the separate card is gone
    assert p.b_check.text() == "بررسی به‌روزرسانی" and p.b_open.text() == "مشاهده و دریافت نسخه جدید"


class _SlowHttp:
    def __init__(self, mode): self.mode = mode
    def get_json(self, url, headers=None, timeout=None):
        import time
        from transia.engines.errors import NetworkError
        time.sleep(0.15)
        if self.mode == "error":
            raise NetworkError("x")
        tag = "v0.3.0" if self.mode == "new" else "v0.2.0"
        return [{"tag_name": tag, "prerelease": False, "draft": False}]


@pytest.mark.parametrize("mode", ["new", "uptodate", "error"])
def test_checking_for_updates_never_moves_the_scroll_position_or_the_focus(win, mode):
    """Regression: disabling the focused button made Qt focus a far-away button and the scroll area jumped to it."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QScrollArea
    w, core, _ = win
    core.updates._http = _SlowHttp(mode)
    w.resize(1080, 560)
    w.show()
    w.show_page(AboutPage)
    p = w.page(AboutPage)
    sa = p.parentWidget()
    while sa is not None and not isinstance(sa, QScrollArea):
        sa = sa.parentWidget()
    w.activateWindow()
    QTest.qWait(150)
    bar = sa.verticalScrollBar()
    assert bar.maximum() > 300
    bar.setValue(0)
    QTest.mouseClick(p.b_check, Qt.MouseButton.LeftButton)
    seen, heights = set(), set()
    for _ in range(25):
        QTest.qWait(25)
        seen.add(bar.value())
        heights.add(bar.maximum())
    assert seen == {0} and len(heights) == 1                          # no scroll, and the page height did not change either
    assert QApplication.focusWidget() is p.b_check and p.b_check.isEnabled()
    assert core.updates.last is not None and core.updates.last.status in ("available", "up_to_date", "error")


def test_update_group_sits_lower_than_the_title_block_top(win):
    from transia.ui.kit import Card
    w, core, _ = win
    w.resize(1080, 700)
    w.show()
    w.show_page(AboutPage)
    p = w.page(AboutPage)
    head = next(c for c in p.findChildren(Card) if c.isAncestorOf(p.b_check))
    off_msg = p.up_msg.mapTo(head, p.up_msg.rect().topLeft()).y()
    off_title = next(l for l in head.findChildren(QLabel) if l.text() == "Transia").mapTo(head, QPoint(0, 0)).y()
    assert off_msg >= 14 + 8 and off_msg > 0 and off_title >= 0           # the whole update group starts below the card's top padding
    assert p.b_check.text() == "بررسی به‌روزرسانی" and p.b_open.text() == "مشاهده و دریافت نسخه جدید"
