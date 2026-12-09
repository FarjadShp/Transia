import threading

import pytest

pytest.importorskip("PySide6")
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from transia.core.config import Settings  # noqa: E402
from transia.core.regions import Monitor  # noqa: E402
from transia.core.service import BlockResult, SentenceResult  # noqa: E402
from transia.core.speaker import SpeakerColors  # noqa: E402
from transia.overlay.manager import OverlayManager, build_segments  # noqa: E402
from transia.overlay.placement import compute_placement, max_text_width  # noqa: E402
from transia.overlay.render import load_fonts, render_subtitle  # noqa: E402
from transia.overlay.style import SubtitleStyle  # noqa: E402

MON = [Monitor(0, 0, 0, 1920, 1080), Monitor(1, 1920, 0, 2560, 1440)]
B0 = (0, 0, 1920, 1080)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def block(tr="کجا داری می‌ری؟", speaker="JASON"):
    return BlockResult(speaker, [SentenceResult("Where?", tr, "engine")])


# ---------------- placement (pure) ----------------------------------------------------------
def test_placement_modes_and_clamping():
    region = (400, 800, 1000, 100)
    assert compute_placement("cover", region, (600, 60), B0) == (600, 820)
    assert compute_placement("below", region, (600, 60), B0) == (600, 906)
    assert compute_placement("above", region, (600, 60), B0) == (600, 734)
    assert compute_placement("fixed_bottom", region, (600, 60), B0) == (660, 1080 - 60 - 54)
    # no room below -> flips above; no room above -> flips below
    assert compute_placement("below", (400, 1000, 1000, 70), (600, 60), B0)[1] == 1000 - 60 - 6
    assert compute_placement("above", (400, 10, 1000, 70), (600, 60), B0)[1] == 10 + 70 + 6
    # never leaves the monitor
    x, y = compute_placement("cover", (1850, 1040, 100, 60), (600, 120), B0)
    assert 0 <= x <= 1920 - 600 and 0 <= y <= 1080 - 120
    assert compute_placement("cover", (2000, 100, 300, 80), (500, 60), (1920, 0, 2560, 1440))[0] >= 1920


def test_max_text_width_never_a_narrow_column():
    assert max_text_width("cover", (0, 0, 100, 40), B0, 0.9) == int(1920 * 0.35)
    assert max_text_width("cover", (0, 0, 1500, 40), B0, 0.9) == 1350
    assert max_text_width("fixed_bottom", (0, 0, 10, 10), B0, 0.8) == 1536


def test_build_segments_colours_speaker_only():
    c = SpeakerColors({"Jason": "#00ff00"})
    assert build_segments("JASON", "سلام", c) == [("JASON: ", "#00ff00"), ("سلام", None)]
    assert build_segments(None, "سلام", c) == [("سلام", None)]
    assert build_segments("JASON", "سلام", SpeakerColors(enabled=False))[0] == ("JASON: ", None)


# ---------------- style validation -------------------------------------------------------------------
def test_style_from_settings_clamps_garbage(tmp_path):
    s = Settings(tmp_path / "s.json")
    s.set("style.size", 9999, save=False)
    s.set("style.weight", "heavy", save=False)
    s.set("style.align", "diagonal", save=False)
    s.set("style.text_color", "red", save=False)
    s.set("style.background.opacity", 7, save=False)
    st = SubtitleStyle.from_settings(s.get)
    assert st.size == 200 and st.weight == 600 and st.align == "center" and st.text_color == "#ffffff" and st.bg_opacity == 1.0


# ---------------- rendering ---------------------------------------------------------------------------
def test_fonts_load_and_render_persian(app):
    assert "Vazirmatn" in load_fonts()
    img = render_subtitle([("JASON: ", "#4fd1ff"), ("کجا داری می‌ری؟", None)], SubtitleStyle(), 900)
    assert 100 < img.width() <= 900 and 30 < img.height() < 200
    assert any(img.pixelColor(x, y).alpha() > 200 for x in range(0, img.width(), 5) for y in range(0, img.height(), 5))


def test_render_options_change_the_image(app):
    segs = [("سلام دنیا", None)]
    plain = render_subtitle(segs, SubtitleStyle(outline_enabled=False), 900)
    bg = render_subtitle(segs, SubtitleStyle(outline_enabled=False, bg_enabled=True, bg_opacity=0.5), 900)
    ol = render_subtitle(segs, SubtitleStyle(outline_enabled=True, outline_width=6), 900)
    top = lambda im: im.pixelColor(im.width() // 2, 2).alpha()                                  # (edge midpoint: corners are rounded)
    assert top(plain) == 0 and 100 < top(bg) < 160                                              # background honours opacity
    assert ol.width() > plain.width()                                                            # outline adds a margin
    big = render_subtitle(segs, SubtitleStyle(size=60), 900)
    assert big.height() > plain.height() * 1.5
    half = render_subtitle(segs, SubtitleStyle(), 900, scale=0.5)
    assert half.height() < render_subtitle(segs, SubtitleStyle(), 900, scale=1.0).height()


def test_long_text_wraps_inside_max_width(app):
    img = render_subtitle([("این یک جمله‌ی خیلی طولانی است " * 8, None)], SubtitleStyle(), 600)
    assert img.width() <= 600 and img.height() > render_subtitle([("کوتاه", None)], SubtitleStyle(), 600).height() * 2


# ---------------- manager -------------------------------------------------------------------------------
def make_mgr(tmp_path, **settings):
    s = Settings(tmp_path / "s.json")
    for k, v in settings.items():
        s.set(k.replace("__", "."), v, save=False)
    return OverlayManager(s, SpeakerColors(), lambda: MON), s


def pump(ms=30):
    QTest.qWait(ms)


def test_show_clear_and_replace(app, tmp_path):
    m, _ = make_mgr(tmp_path)
    m.show("r1", block(), (400, 800, 1000, 100))
    pump()
    w = m.windows["r1"]
    assert w.isVisible() and w._img is not None
    first = w._img.size()
    m.show("r1", block("یک جمله‌ی خیلی بلندتر که چند کلمه‌ی بیشتری دارد و باید پنجره را بزرگ‌تر کند"), (400, 800, 1000, 100))
    pump()
    assert m.windows["r1"] is w and w._img.size() != first                          # same window reused, re-rendered
    m.clear("r1")
    pump()
    assert "r1" not in m.windows
    m.clear("never-existed")
    pump()


def test_thread_safe_calls(app, tmp_path):
    m, _ = make_mgr(tmp_path)
    t = threading.Thread(target=lambda: m.show("r2", block(), (100, 100, 800, 80)))
    t.start(); t.join()
    pump()
    assert "r2" in m.windows
    t = threading.Thread(target=lambda: m.clear_all())
    t.start(); t.join()
    pump()
    assert not m.windows


def test_empty_translation_creates_nothing(app, tmp_path):
    m, _ = make_mgr(tmp_path)
    m.show("r3", BlockResult(None, [SentenceResult("x", None, "unavailable")]), (0, 0, 100, 100))
    pump()
    assert not m.windows


def test_live_style_change_rerenders_existing_overlay(app, tmp_path):
    m, s = make_mgr(tmp_path)
    m.show("r4", block(), (400, 800, 1000, 100))
    pump()
    before = m.windows["r4"]._img.height()
    s.set("style.size", 60, save=False)                                             # user moves the slider
    assert m.windows["r4"]._img.height() > before * 1.5
    s.set("style.background.enabled", True, save=False)
    im = m.windows["r4"]._img
    assert im.pixelColor(im.width() // 2, 2).alpha() > 0
    s.set("speakers.enabled", False, save=False)
    assert m.colors.enabled is False


def test_hide_show_toggle_keeps_content(app, tmp_path):
    m, _ = make_mgr(tmp_path)
    m.show("r5", block(), (400, 800, 1000, 100))
    pump()
    assert m.toggle() is False and not m.windows["r5"].isVisible()
    assert m.toggle() is True and m.windows["r5"].isVisible()


def test_once_overlay_disappears_by_itself(app, tmp_path):
    m, _ = make_mgr(tmp_path, display__once_seconds=0.15)
    m.show("once", block(), (400, 800, 1000, 100))
    pump(40)
    assert "once" in m.windows
    pump(300)
    assert "once" not in m.windows
    m.show("r6", block(), (400, 800, 1000, 100))                                    # persistent ones never expire
    pump(300)
    assert "r6" in m.windows


def test_second_monitor_uses_its_own_scale(app, tmp_path):
    m, _ = make_mgr(tmp_path)
    m.show("a", block(), (400, 800, 1000, 100))                                     # 1080p monitor
    m.show("b", block(), (2400, 1200, 1000, 100))                                   # 1440p monitor => larger font
    pump()
    assert m.windows["b"]._img.height() > m.windows["a"]._img.height()
