"""Overlay windows: one click-through subtitle window per region (plus one-shot ones).

Thread model: ``show`` / ``clear`` may be called from ANY thread (runner/worker threads);
they only emit Qt signals, and all widget work happens on the GUI thread.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject, QPoint, QRect, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtWidgets import QWidget

from ..core.regions import Monitor
from ..core.speaker import SpeakerColors
from . import native
from .placement import compute_placement, max_text_width
from .render import render_subtitle
from .style import SubtitleStyle


def build_segments(speaker: str | None, translation: str, colors: SpeakerColors) -> list[tuple[str, str | None]]:
    if speaker:
        return [(f"{speaker}: ", colors.color_for(speaker)), (translation, None)]
    return [(translation, None)]


class OverlayWindow(QWidget):
    def __init__(self, exclude_capture: bool):
        super().__init__(None)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput
                            | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.NoDropShadowWindowHint)
        for attr in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating,
                     Qt.WidgetAttribute.WA_TransparentForMouseEvents, Qt.WidgetAttribute.WA_NoSystemBackground):
            self.setAttribute(attr, True)
        self._img: QImage | None = None
        self._exclude = exclude_capture
        self._native_ready = False

    def set_image(self, img: QImage) -> None:
        self._img = img
        self.update()

    def paintEvent(self, _):
        if self._img is not None:
            p = QPainter(self)
            p.drawImage(0, 0, self._img)

    def place(self, x: int, y: int, w: int, h: int) -> None:
        """x, y, w, h in PHYSICAL pixels."""
        dpr = self.devicePixelRatioF() or 1.0
        if not self.isVisible():
            self.setGeometry(round(x / dpr), round(y / dpr), max(1, round(w / dpr)), max(1, round(h / dpr)))
            self.show()
        hwnd = int(self.winId())
        if native.ON_WINDOWS:
            if not self._native_ready:
                native.make_overlay_window(hwnd)
                native.exclude_from_capture(hwnd, self._exclude)
                self._native_ready = True
            native.move_topmost(hwnd, x, y, w, h)
        else:
            self.setGeometry(round(x / dpr), round(y / dpr), max(1, round(w / dpr)), max(1, round(h / dpr)))

    def set_exclude_capture(self, on: bool) -> None:
        self._exclude = on
        if self._native_ready:
            native.exclude_from_capture(int(self.winId()), on)

    def reassert_topmost(self) -> None:
        if native.ON_WINDOWS and self.isVisible() and self._native_ready:
            g = self.geometry()
            dpr = self.devicePixelRatioF() or 1.0
            native.move_topmost(int(self.winId()), round(g.x() * dpr), round(g.y() * dpr),
                                round(g.width() * dpr), round(g.height() * dpr))


class OverlayManager(QObject):
    _show_sig = Signal(str, object, tuple, str)
    _clear_sig = Signal(str)
    _clear_all_sig = Signal()

    def __init__(self, settings, colors: SpeakerColors, monitors: Callable[[], list[Monitor]], parent=None):
        super().__init__(parent)
        self.settings, self.colors, self._monitors = settings, colors, monitors
        self.style = SubtitleStyle.from_settings(settings.get)
        self.windows: dict[str, OverlayWindow] = {}
        self._last: dict[str, tuple] = {}                  # rid -> (speaker, translation, rect)
        self._once_timers: dict[str, QTimer] = {}
        self.visible = True
        self._show_sig.connect(self._on_show, Qt.ConnectionType.QueuedConnection)
        self._clear_sig.connect(self._on_clear, Qt.ConnectionType.QueuedConnection)
        self._clear_all_sig.connect(self._on_clear_all, Qt.ConnectionType.QueuedConnection)
        self._raise_timer = QTimer(self)
        self._raise_timer.setInterval(1500)               # borderless games can re-take the top; reclaim it
        self._raise_timer.timeout.connect(lambda: [w.reassert_topmost() for w in self.windows.values()])
        self._raise_timer.start()
        settings.on_change(self._settings_changed)

    # ---- thread-safe API ----------------------------------------------------------
    def show(self, region_id: str, result, rect: tuple, source: str = "") -> None:
        self._show_sig.emit(region_id, result, tuple(rect), source)

    def clear(self, region_id: str) -> None:
        self._clear_sig.emit(region_id)

    def clear_all(self) -> None:
        self._clear_all_sig.emit()

    # ---- GUI-thread slots ---------------------------------------------------------------
    def _on_show(self, rid: str, result, rect: tuple, _source: str) -> None:
        if not getattr(result, "translation", ""):
            return
        self._last[rid] = (result.speaker, result.translation, rect)
        self._render_and_place(rid)
        if rid.startswith("once"):                         # one-shot: not persistent, disappears by itself
            t = self._once_timers.get(rid)
            if t is None:
                t = QTimer(self)
                t.setSingleShot(True)
                t.timeout.connect(lambda r=rid: self._on_clear(r))
                self._once_timers[rid] = t
            t.start(int(float(self.settings.get("display.once_seconds", 6)) * 1000))   # restart = new text, new countdown

    def _on_clear(self, rid: str) -> None:
        self._last.pop(rid, None)
        w = self.windows.pop(rid, None)
        if w is not None:
            w.hide()
            w.deleteLater()
        t = self._once_timers.pop(rid, None)
        if t is not None:
            t.stop()
            t.deleteLater()

    def _on_clear_all(self) -> None:
        for rid in list(self._last) + list(self.windows):
            self._on_clear(rid)

    # ---- rendering / placement ------------------------------------------------------------
    def _bounds_for(self, rect: tuple) -> Monitor:
        mons = self._monitors()
        l, t, w, h = rect
        cx, cy = l + w // 2, t + h // 2
        for m in mons:
            if m.left <= cx < m.left + m.width and m.top <= cy < m.top + m.height:
                return m
        return mons[0] if mons else Monitor(0, 0, 0, 1920, 1080)

    def _render_and_place(self, rid: str) -> None:
        if rid not in self._last:
            return
        speaker, text, rect = self._last[rid]
        mon = self._bounds_for(rect)
        bounds = (mon.left, mon.top, mon.width, mon.height)
        win = self.windows.get(rid)
        if win is None:
            win = self.windows[rid] = OverlayWindow(bool(self.settings.get("overlay.exclude_from_capture", True)))
        st = self.style
        scale = mon.height / 1080.0
        mw = max_text_width(st.position, rect, bounds, st.max_width_frac)
        for _ in range(2):                                   # 2nd pass only if the window landed on a monitor with another DPI
            dpr = win.devicePixelRatioF() or 1.0
            img = render_subtitle(build_segments(speaker, text, self.colors), st, mw, scale, dpr)
            pw, ph = img.width(), img.height()               # physical pixels
            x, y = compute_placement(st.position, rect, (pw, ph), bounds)
            win.set_image(img)
            win.place(x, y, pw, ph)
            if abs((win.devicePixelRatioF() or 1.0) - dpr) < 0.01:
                break
        if not self.visible:
            win.hide()

    # ---- live settings / visibility -----------------------------------------------------------------
    def _settings_changed(self, key: str) -> None:
        if key.startswith(("style", "speakers", "display")):
            self.refresh_style()
        if key.startswith("overlay.exclude"):
            for w in self.windows.values():
                w.set_exclude_capture(bool(self.settings.get("overlay.exclude_from_capture", True)))

    def refresh_style(self) -> None:
        """Re-read appearance settings and re-render everything on screen (live preview)."""
        self.style = SubtitleStyle.from_settings(self.settings.get)
        self.colors.enabled = bool(self.settings.get("speakers.enabled", True))
        self.colors.mapping = {k.casefold(): v for k, v in (self.settings.get("speakers.colors", {}) or {}).items()}
        for rid in list(self._last):
            self._render_and_place(rid)

    def set_visible(self, on: bool) -> None:
        self.visible = on
        for rid, w in self.windows.items():
            if on:
                self._render_and_place(rid)
            else:
                w.hide()

    def toggle(self) -> bool:
        self.set_visible(not self.visible)
        return self.visible
