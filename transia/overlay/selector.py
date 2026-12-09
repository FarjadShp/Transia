"""Region selection with the mouse (draw, move, resize, redo), DPI-proof.

How it stays correct on mixed-DPI, multi-monitor setups: the caller takes a screenshot of each
monitor in PHYSICAL pixels; each monitor gets one window showing its screenshot. A selection is
made in that window's logical coordinates and converted with the ratio
``monitor.physical_size / window.logical_size`` - no assumption about Qt's DPI scaling rules.
"""
from __future__ import annotations

from typing import Callable

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..core.regions import Monitor

Rect = tuple[int, int, int, int]
HANDLES = ("tl", "t", "tr", "r", "br", "b", "bl", "l")


def local_to_physical(rect: tuple[float, float, float, float], win_size: tuple[float, float], mon: Monitor) -> Rect:
    sx, sy = mon.width / max(1.0, win_size[0]), mon.height / max(1.0, win_size[1])
    x, y, w, h = rect
    left, top = round(x * sx), round(y * sy)
    right, bottom = round((x + w) * sx), round((y + h) * sy)
    left, top = max(0, min(left, mon.width - 1)), max(0, min(top, mon.height - 1))
    right, bottom = max(left + 1, min(right, mon.width)), max(top + 1, min(bottom, mon.height))
    return mon.left + left, mon.top + top, right - left, bottom - top


def physical_to_local(rect: Rect, win_size: tuple[float, float], mon: Monitor) -> tuple[float, float, float, float]:
    sx, sy = win_size[0] / mon.width, win_size[1] / mon.height
    return (rect[0] - mon.left) * sx, (rect[1] - mon.top) * sy, rect[2] * sx, rect[3] * sy


class SelectionModel:
    """Pure drag/move/resize logic in widget coordinates (no Qt) -> unit-testable."""

    def __init__(self, width: float, height: float, min_size: float = 12.0, grab: float = 9.0):
        self.w, self.h, self.min_size, self.grab = width, height, min_size, grab
        self.rect: list[float] | None = None            # x0, y0, x1, y1 (normalised: x0<x1, y0<y1)
        self._mode: str | None = None
        self._anchor = (0.0, 0.0)
        self._orig: list[float] | None = None

    def set_rect(self, x, y, w, h) -> None:
        self.rect = [x, y, x + w, y + h]

    def reset(self) -> None:
        self.rect, self._mode, self._orig = None, None, None

    def value(self) -> tuple[float, float, float, float] | None:
        if not self.rect or not self.valid():
            return None
        x0, y0, x1, y1 = self.rect
        return x0, y0, x1 - x0, y1 - y0

    def valid(self) -> bool:
        return bool(self.rect) and (self.rect[2] - self.rect[0]) >= self.min_size and (self.rect[3] - self.rect[1]) >= self.min_size

    def handle_points(self) -> dict[str, tuple[float, float]]:
        if not self.rect:
            return {}
        x0, y0, x1, y1 = self.rect
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        return {"tl": (x0, y0), "t": (mx, y0), "tr": (x1, y0), "r": (x1, my), "br": (x1, y1), "b": (mx, y1), "bl": (x0, y1), "l": (x0, my)}

    def hit(self, x: float, y: float) -> str | None:
        if not self.rect:
            return None
        for name, (hx, hy) in self.handle_points().items():
            if abs(x - hx) <= self.grab and abs(y - hy) <= self.grab:
                return name
        x0, y0, x1, y1 = self.rect
        return "move" if x0 <= x <= x1 and y0 <= y <= y1 else None

    def _clamp(self, x, y):
        return max(0.0, min(x, self.w)), max(0.0, min(y, self.h))

    def press(self, x: float, y: float) -> None:
        h = self.hit(x, y)
        if h:
            self._mode, self._anchor, self._orig = h, (x, y), list(self.rect)
        else:
            x, y = self._clamp(x, y)
            self._mode, self._anchor, self._orig = "draw", (x, y), None
            self.rect = [x, y, x, y]

    def drag(self, x: float, y: float) -> None:
        if self._mode is None:
            return
        x, y = self._clamp(x, y)
        if self._mode == "draw":
            ax, ay = self._anchor
            self.rect = [min(ax, x), min(ay, y), max(ax, x), max(ay, y)]
        elif self._mode == "move":
            o = self._orig
            dx, dy = x - self._anchor[0], y - self._anchor[1]
            dx = max(-o[0], min(dx, self.w - o[2]))
            dy = max(-o[1], min(dy, self.h - o[3]))
            self.rect = [o[0] + dx, o[1] + dy, o[2] + dx, o[3] + dy]
        else:
            x0, y0, x1, y1 = self._orig
            if "l" in self._mode:
                x0 = x
            if "r" in self._mode:
                x1 = x
            if "t" in self._mode:
                y0 = y
            if "b" in self._mode:
                y1 = y
            self.rect = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]   # dragging past the opposite edge flips

    def release(self) -> None:
        self._mode = None
        if self.rect and not self.valid():
            self.reset()                                # a stray click is not a region


class SelectorWindow(QWidget):
    committed = Signal(object, object)                  # (physical rect, this window)
    cancelled = Signal()

    def __init__(self, mon: Monitor, shot: np.ndarray | None, existing: list[Rect], initial: Rect | None,
                 auto_commit: bool = False, hint: str | None = None):
        super().__init__(None)
        self.mon = mon
        self._auto_commit = auto_commit                   # one-shot translation: releasing the mouse confirms the selection
        self._hint = hint or "ناحیه را با ماوس بکشید  •  Enter = تأیید  •  Esc = لغو  •  Delete = رسم دوباره"
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._shot: QImage | None = None
        if shot is not None and shot.size:
            h, w = shot.shape[:2]
            self._shot = QImage(np.ascontiguousarray(shot[:, :, :3]).data, w, h, 3 * w, QImage.Format.Format_BGR888).copy()
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)   # no screenshot: dim the live screen
        self._existing, self._initial = existing, initial
        self.model = SelectionModel(max(1, self.width()), max(1, self.height()))

    def prepare(self) -> None:
        """Call after the window has its final size."""
        self.model = SelectionModel(max(1, self.width()), max(1, self.height()))
        if self._initial is not None:
            self.model.set_rect(*physical_to_local(self._initial, (self.width(), self.height()), self.mon))

    def result_rect(self) -> Rect | None:
        v = self.model.value()
        return None if v is None else local_to_physical(v, (self.width(), self.height()), self.mon)

    # ---- painting -------------------------------------------------------------------------------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        full = QRectF(0, 0, self.width(), self.height())
        if self._shot is not None:
            p.drawImage(full, self._shot)
        p.fillRect(full, QColor(0, 0, 0, 120))
        for er in self._existing:
            x, y, w, h = physical_to_local(er, (self.width(), self.height()), self.mon)
            p.setPen(QPen(QColor(255, 255, 255, 110), 1, Qt.PenStyle.DashLine))
            p.drawRect(QRectF(x, y, w, h))
        v = self.model.rect
        if v:
            x0, y0, x1, y1 = v
            r = QRectF(x0, y0, x1 - x0, y1 - y0)
            if self._shot is not None:                  # un-dim the selected area
                p.drawImage(r, self._shot, QRectF(r.x() * self._shot.width() / self.width(), r.y() * self._shot.height() / self.height(),
                                                  r.width() * self._shot.width() / self.width(), r.height() * self._shot.height() / self.height()))
            else:
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
                p.fillRect(r, Qt.GlobalColor.transparent)
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setPen(QPen(QColor("#4fd1ff"), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r)
            p.setBrush(QColor("#4fd1ff"))
            for hx, hy in self.model.handle_points().values():
                p.drawEllipse(QPointF(hx, hy), 4.5, 4.5)
            pr = local_to_physical((x0, y0, x1 - x0, y1 - y0), (self.width(), self.height()), self.mon)
            p.setFont(QFont("Vazirmatn", 10))
            p.setPen(QColor("white"))
            p.drawText(QPointF(x0 + 4, max(14, y0 - 6)), f"{pr[2]} × {pr[3]}")
        p.setPen(QColor("white"))
        p.setFont(QFont("Vazirmatn", 11))
        p.drawText(QRectF(0, 14, self.width(), 30), Qt.AlignmentFlag.AlignHCenter, self._hint)

    # ---- input ------------------------------------------------------------------------------------
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.model.reset()
        elif e.button() == Qt.MouseButton.LeftButton:
            self.model.press(e.position().x(), e.position().y())
        self.update()

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton:
            self.model.drag(e.position().x(), e.position().y())
        else:
            h = self.model.hit(e.position().x(), e.position().y())
            self.setCursor({"move": Qt.CursorShape.SizeAllCursor, "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
                            "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
                            "tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                            "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor}.get(h, Qt.CursorShape.CrossCursor))
        self.update()

    def mouseReleaseEvent(self, e):
        drew = self.model._mode == "draw"
        self.model.release()
        self.update()
        if self._auto_commit and drew and self.model.valid():
            self._commit()

    def mouseDoubleClickEvent(self, e):
        self._commit()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._commit()
        elif e.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
        elif e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.model.reset()
            self.update()

    def _commit(self) -> None:
        r = self.result_rect()
        if r is not None:
            self.committed.emit(r, self)


def screen_for(mon: Monitor, screens) -> object | None:
    """Match our physical monitor to a QScreen: by physical size first, then by index."""
    cands = [s for s in screens if round(s.size().width() * s.devicePixelRatio()) == mon.width
             and round(s.size().height() * s.devicePixelRatio()) == mon.height]
    if len(cands) == 1:
        return cands[0]
    if cands:
        return cands[min(mon.index, len(cands) - 1)]
    return screens[mon.index] if mon.index < len(screens) else (screens[0] if screens else None)


class RegionSelector(QObject):
    """Opens one selector window per monitor. Emits ``finished(rect | None)`` exactly once."""
    finished = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._wins: list[SelectorWindow] = []

    @property
    def active(self) -> bool:
        return bool(self._wins)

    def start(self, monitors: list[Monitor], shots: dict[int, np.ndarray | None], existing: list[Rect] | None = None,
              initial: Rect | None = None, auto_commit: bool = False, hint: str | None = None) -> None:
        if self._wins:
            return
        screens = QGuiApplication.screens()
        for mon in monitors:
            inside = lambda r: mon.left <= r[0] < mon.left + mon.width and mon.top <= r[1] < mon.top + mon.height
            win = SelectorWindow(mon, shots.get(mon.index), [r for r in (existing or []) if inside(r)],
                                 initial if initial and inside(initial) else None, auto_commit, hint)
            scr = screen_for(mon, screens)
            if scr is not None:
                win.setScreen(scr)
                win.setGeometry(scr.geometry())
            win.committed.connect(lambda r, w: self._done(r))
            win.cancelled.connect(lambda: self._done(None))
            self._wins.append(win)
            win.showFullScreen()
            win.prepare()
        if self._wins:
            self._wins[0].activateWindow()
            self._wins[0].setFocus()

    def _done(self, rect: Rect | None) -> None:
        wins, self._wins = self._wins, []
        for w in wins:
            w.hide()
            w.deleteLater()
        if wins:
            self.finished.emit(rect)
