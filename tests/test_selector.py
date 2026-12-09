import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from transia.core.regions import Monitor  # noqa: E402
from transia.overlay.selector import (RegionSelector, SelectionModel, SelectorWindow, local_to_physical,  # noqa: E402
                                      physical_to_local, screen_for)

M0 = Monitor(0, 0, 0, 1920, 1080)
M1 = Monitor(1, 1920, 0, 2560, 1440)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


# ---------------- mapping ---------------------------------------------------------------------
def test_local_to_physical_handles_dpi_ratios():
    assert local_to_physical((100, 50, 300, 80), (1920, 1080), M0) == (100, 50, 300, 80)           # 100% scale
    assert local_to_physical((100, 50, 300, 80), (1280, 720), M0) == (150, 75, 450, 120)           # 150% scale
    assert local_to_physical((100, 50, 300, 80), (1280, 720), M1)[0] == 1920 + 200                 # 2nd monitor offset
    r = local_to_physical((-20, -20, 5000, 5000), (1920, 1080), M0)                                 # clamped to the monitor
    assert r == (0, 0, 1920, 1080)


def test_physical_local_roundtrip():
    for win in [(1920, 1080), (1280, 720), (960, 540)]:
        phys = (2000, 300, 640, 200)
        loc = physical_to_local(phys, (win[0] * 2560 / 1920 if False else win[0], win[1]), M1) if False else physical_to_local(phys, (2560 * win[0] / 1920, 1440 * win[1] / 1080), M1)
        assert local_to_physical(loc, (2560 * win[0] / 1920, 1440 * win[1] / 1080), M1) == phys


# ---------------- model (pure) -----------------------------------------------------------------
def test_draw_in_any_direction_and_clamp():
    m = SelectionModel(800, 600)
    m.press(300, 200); m.drag(100, 50); m.release()                  # dragging up-left
    assert m.value() == (100, 50, 200, 150)
    m.reset(); m.press(700, 500); m.drag(900, 700); m.release()      # beyond the edge: clamped
    assert m.value() == (700, 500, 100, 100)


def test_stray_click_is_not_a_region():
    m = SelectionModel(800, 600)
    m.press(100, 100); m.drag(103, 104); m.release()
    assert m.value() is None and m.rect is None


def test_move_stays_inside_and_keeps_size():
    m = SelectionModel(800, 600)
    m.set_rect(100, 100, 200, 100)
    m.press(150, 150); m.drag(900, 900); m.release()
    assert m.value() == (600, 500, 200, 100)
    m.press(650, 520); m.drag(-500, -500); m.release()
    assert m.value() == (0, 0, 200, 100)


def test_resize_each_handle_and_flip():
    base = (100, 100, 200, 100)
    cases = {"r": (330, 150, (100, 100, 230, 100)), "l": (60, 150, (60, 100, 240, 100)),
             "b": (200, 260, (100, 100, 200, 160)), "t": (200, 40, (100, 40, 200, 160)),
             "br": (400, 300, (100, 100, 300, 200)), "tl": (50, 50, (50, 50, 250, 150))}
    for h, (x, y, want) in cases.items():
        m = SelectionModel(800, 600)
        m.set_rect(*base)
        hx, hy = m.handle_points()[h]
        m.press(hx, hy)
        assert m._mode == h
        m.drag(x, y); m.release()
        assert m.value() == want, h
    m = SelectionModel(800, 600); m.set_rect(*base)
    m.press(*m.handle_points()["r"]); m.drag(40, 150); m.release()   # drag the right edge past the left edge
    assert m.value() == (40, 100, 60, 100)


def test_hit_priority_handles_over_move():
    m = SelectionModel(800, 600)
    m.set_rect(100, 100, 200, 100)
    assert m.hit(100, 100) == "tl" and m.hit(200, 150) == "move" and m.hit(5, 5) is None


# ---------------- Qt window ------------------------------------------------------------------------
def make_win(app, mon=M0, size=(960, 540), initial=None, shot=True):
    arr = np.full((mon.height, mon.width, 3), 60, np.uint8) if shot else None
    w = SelectorWindow(mon, arr, [], initial)
    w.resize(*size)
    w.show()
    w.prepare()
    return w


def drag(w, a, b):
    QTest.mousePress(w, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*a))
    w.model.drag(*b)                         # QTest.mouseMove cannot carry the pressed button, so feed the move directly
    QTest.mouseRelease(w, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*b))


def test_window_draw_confirm_with_enter_maps_to_physical(app):
    w = make_win(app)
    got = []
    w.committed.connect(lambda r, _w: got.append(r))
    drag(w, (100, 100), (400, 200))
    assert w.result_rect() == (200, 200, 600, 200)                   # 960x540 window on a 1920x1080 monitor => x2
    QTest.keyClick(w, Qt.Key.Key_Return)
    assert got == [(200, 200, 600, 200)]


def test_window_escape_and_delete_and_nothing_to_confirm(app):
    w = make_win(app)
    hit = []
    w.cancelled.connect(lambda: hit.append("cancel"))
    w.committed.connect(lambda *a: hit.append("commit"))
    QTest.keyClick(w, Qt.Key.Key_Return)
    assert hit == []                                                 # Enter without a selection does nothing
    drag(w, (50, 50), (300, 150))
    QTest.keyClick(w, Qt.Key.Key_Delete)
    assert w.result_rect() is None
    QTest.keyClick(w, Qt.Key.Key_Escape)
    assert hit == ["cancel"]


def test_window_edits_an_existing_region(app):
    w = make_win(app, initial=(400, 400, 800, 200))
    assert w.result_rect() == (400, 400, 800, 200)
    m = w.model
    hx, hy = m.handle_points()["br"]
    drag(w, (int(hx), int(hy)), (int(hx) + 50, int(hy) + 25))
    assert w.result_rect() == (400, 400, 900, 250)


def test_window_without_screenshot_still_works(app):
    w = make_win(app, shot=False)
    drag(w, (100, 100), (300, 200))
    assert w.result_rect() == (200, 200, 400, 200)
    w.grab()                                                          # paints without a screenshot (no crash)


def test_selector_emits_once_and_cleans_up(app):
    sel, got = RegionSelector(), []
    sel.finished.connect(got.append)
    sel.start([M0], {0: np.full((1080, 1920, 3), 80, np.uint8)}, existing=[(10, 10, 100, 50)], initial=None)
    assert sel.active and len(sel._wins) == 1
    win = sel._wins[0]
    win.model.set_rect(10, 10, 200, 100)
    win._commit()
    assert len(got) == 1 and got[0] is not None and not sel.active
    sel.start([M0], {}, None, None)
    sel._wins[0].cancelled.emit()
    assert got[-1] is None and len(got) == 2


def test_screen_for_matches_by_physical_size(app):
    class S:
        def __init__(self, w, h, dpr): self._s, self._d = (w, h), dpr
        def size(self):
            from PySide6.QtCore import QSize
            return QSize(*self._s)
        def devicePixelRatio(self): return self._d
    a, b = S(1920, 1080, 1.0), S(1706, 960, 1.5)                    # 2560x1440 at 150%
    assert screen_for(M0, [b, a]) is a and screen_for(M1, [a, b]) is b
