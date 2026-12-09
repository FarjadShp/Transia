"""Windows Graphics Capture (WGC) and DXGI Desktop Duplication through ``windows_capture``.

This is the same library and the same *window-capture* approach used by the
reference game translator: capturing the GAME WINDOW's own surface means
 * our overlay (a different window) is never inside the picture -> no
   "translating our own translation" and no hide/show flicker,
 * borderless / windowed / most fullscreen-optimized games work,
 * the game may be partly covered by other windows.

API facts used (read from the installed library, not guessed):
  WindowsCapture(cursor_capture, draw_border, minimum_update_interval, monitor_index (>=1),
                 window_hwnd) ; @capture.event on_frame_arrived(frame, control) / on_closed() ;
  start_free_threaded() -> control(stop / is_finished / wait) ; frame.frame_buffer = BGRA view that is
  only valid inside the callback (so we copy) ;
  DxgiDuplicationSession(monitor_index) ; acquire_frame(timeout_ms) -> frame|None ;
  frame.to_bgr() ; recreate() after 'Duplication access lost'.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

import numpy as np

from ..core.regions import Monitor
from .base import CaptureBackend, CaptureError, Rect, WindowGone


def _import_wc():
    try:
        import windows_capture
        return windows_capture
    except ImportError as exc:
        raise CaptureError("بسته‌ی windows-capture نصب نیست (pip install windows-capture).") from exc


class _WgcSession:
    """One running WGC capture; keeps a copy of the latest frame (BGRA)."""

    def __init__(self, wc, *, monitor_index: int | None = None, hwnd: int | None = None, min_interval_ms: int = 100):
        self.wc, self.monitor_index, self.hwnd = wc, monitor_index, hwnd
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self.seq = 0
        self.closed = False
        self.error = ""
        kw = dict(cursor_capture=False, draw_border=False, minimum_update_interval=int(min_interval_ms))
        if hwnd is not None:
            kw["window_hwnd"] = int(hwnd)
        else:
            kw["monitor_index"] = monitor_index
        self._cap = wc.WindowsCapture(**kw)
        session = self

        @self._cap.event
        def on_frame_arrived(frame, control):               # name is required by the library
            try:
                buf = frame.frame_buffer.copy()             # the mapped buffer dies after the callback
                with session._lock:
                    session._frame, session.seq = buf, session.seq + 1
            except Exception as exc:
                session.error = repr(exc)

        @self._cap.event
        def on_closed():
            session.closed = True

        self._control = self._cap.start_free_threaded()

    def latest(self) -> np.ndarray | None:
        with self._lock:
            return self._frame

    def wait_first(self, timeout: float) -> np.ndarray | None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            f = self.latest()
            if f is not None or self.closed:
                return f
            time.sleep(0.02)
        return self.latest()

    def stop(self) -> None:
        try:
            self._control.stop()
        except Exception:
            pass
        try:
            self._control.wait()
        except Exception:
            pass


def crop_bgr(frame_bgra: np.ndarray, rect_in_frame: tuple[float, float, float, float]) -> np.ndarray | None:
    """Crop (x, y, w, h) out of a BGRA frame -> contiguous BGR copy; None if outside / empty."""
    fh, fw = frame_bgra.shape[:2]
    x, y, w, h = rect_in_frame
    x0, y0 = max(0, int(round(x))), max(0, int(round(y)))
    x1, y1 = min(fw, int(round(x + w))), min(fh, int(round(y + h)))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return np.ascontiguousarray(frame_bgra[y0:y1, x0:x1, :3])


class WgcWindowBackend(CaptureBackend):
    """Captures one window. ``rect`` arguments are virtual-desktop pixels (like every backend)."""
    name = "wgc-window"

    def __init__(self, winapi, hwnd: int, *, wc=None, min_interval_ms: int = 100,
                 clock: Callable[[], float] = time.monotonic, retry_s: float = 1.5):
        self.api, self.hwnd, self._wc = winapi, hwnd, wc or _import_wc()
        self.min_interval_ms, self._clock, self.retry_s = min_interval_ms, clock, retry_s
        self._session: _WgcSession | None = None
        self._next_try = 0.0
        self._start()

    def _start(self) -> None:
        self._session = _WgcSession(self._wc, hwnd=self.hwnd, min_interval_ms=self.min_interval_ms)

    def monitors(self) -> list[Monitor]:
        return []

    def client_rect(self) -> Rect | None:
        if not self.api.is_window(self.hwnd) or self.api.is_minimized(self.hwnd):
            return None
        return self.api.client_rect(self.hwnd)

    def _ensure(self) -> _WgcSession:
        s = self._session
        if s is not None and not s.closed:
            return s
        if not self.api.is_window(self.hwnd):
            raise WindowGone("پنجره‌ی بازی بسته شده یا پیدا نشد.")
        if self._clock() < self._next_try:
            raise CaptureError("capture پنجره در حال راه‌اندازی مجدد است.")
        self._next_try = self._clock() + self.retry_s       # back-off: never hammer a failing start
        if s is not None:
            s.stop()
        self._start()
        return self._session

    def grab(self, rect: Rect):
        s = self._ensure()
        frame = s.latest()
        if frame is None:
            return None                                      # first frame not delivered yet
        if self.api.is_minimized(self.hwnd):
            return None                                      # WGC delivers nothing for minimized windows
        fb = self.api.frame_bounds(self.hwnd)
        if not fb:
            return None
        fh, fw = frame.shape[:2]
        sx, sy = fw / max(1, fb[2]), fh / max(1, fb[3])      # ~1.0; protects against DPI rounding
        l, t, w, h = rect
        return crop_bgr(frame, ((l - fb[0]) * sx, (t - fb[1]) * sy, w * sx, h * sy))

    def probe_black(self):
        f = self._session.latest() if self._session else None
        return None if f is None else bool(f[::16, ::16, :3].mean() < 2.0 and f[::16, ::16, :3].std() < 1.0)

    def close(self) -> None:
        if self._session:
            self._session.stop()
            self._session = None


class WgcMonitorBackend(CaptureBackend):
    """Captures whole monitors (one WGC session per monitor, created lazily)."""
    name = "wgc-monitor"

    def __init__(self, monitors: Callable[[], list[Monitor]], *, wc=None, min_interval_ms: int = 100,
                 first_frame_timeout: float = 1.5):
        self._wc, self._mons, self.min_interval_ms = wc or _import_wc(), monitors, min_interval_ms
        self.first_frame_timeout = first_frame_timeout
        self._sessions: dict[int, _WgcSession] = {}

    def monitors(self) -> list[Monitor]:
        return self._mons()

    def _session_for(self, mon: Monitor) -> _WgcSession:
        s = self._sessions.get(mon.index)
        if s is not None and not s.closed:
            return s
        if s is not None:
            s.stop()
        self._sessions.pop(mon.index, None)
        n = len(self._mons())
        # our index is 0-based; the library's is 1-based. Verify by frame size and fall back to the others.
        for idx in [mon.index + 1] + [i for i in range(1, n + 1) if i != mon.index + 1]:
            cand = _WgcSession(self._wc, monitor_index=idx, min_interval_ms=self.min_interval_ms)
            f = cand.wait_first(self.first_frame_timeout)
            if f is not None and f.shape[:2] == (mon.height, mon.width):
                self._sessions[mon.index] = cand
                return cand
            cand.stop()
        raise CaptureError(f"capture مانیتور {mon.index} شروع نشد.")

    def grab(self, rect: Rect):
        l, t, w, h = rect
        mon = next((m for m in self._mons() if m.left <= l < m.left + m.width and m.top <= t < m.top + m.height), None)
        if mon is None:
            return None
        frame = self._session_for(mon).latest()
        return None if frame is None else crop_bgr(frame, (l - mon.left, t - mon.top, w, h))

    def probe_black(self):
        for s in self._sessions.values():
            f = s.latest()
            if f is not None:
                return bool(f[::16, ::16, :3].mean() < 2.0 and f[::16, ::16, :3].std() < 1.0)
        return None

    def close(self) -> None:
        for s in self._sessions.values():
            s.stop()
        self._sessions.clear()


class DxgiBackend(CaptureBackend):
    """DXGI Desktop Duplication (monitor level). Sees many fullscreen games where GDI is black."""
    name = "dxgi"
    LOST_MARKERS = ("lost", "recreate", "access")

    def __init__(self, monitors: Callable[[], list[Monitor]], *, wc=None, timeout_ms: int = 8):
        self._wc, self._mons, self.timeout_ms = wc or _import_wc(), monitors, timeout_ms
        self._sess: dict[int, object] = {}
        self._last: dict[int, np.ndarray] = {}

    def monitors(self) -> list[Monitor]:
        return self._mons()

    def _session(self, mon: Monitor):
        if mon.index not in self._sess:
            self._sess[mon.index] = self._wc.DxgiDuplicationSession(mon.index + 1)
        return self._sess[mon.index]

    def _frame(self, mon: Monitor) -> np.ndarray | None:
        for attempt in (0, 1):
            try:
                fr = self._session(mon).acquire_frame(self.timeout_ms)
                if fr is not None:
                    self._last[mon.index] = np.ascontiguousarray(fr.to_bgr())
                return self._last.get(mon.index)             # None only before the very first frame
            except Exception as exc:
                msg = str(exc).lower()
                if attempt == 0 and any(m in msg for m in self.LOST_MARKERS):
                    sess = self._sess.pop(mon.index, None)    # fullscreen switch / UAC / mode change: recreate
                    try:
                        sess and sess.recreate()
                    except Exception:
                        pass
                    continue
                raise CaptureError(f"DXGI: {exc}") from exc
        return self._last.get(mon.index)

    def grab(self, rect: Rect):
        l, t, w, h = rect
        mon = next((m for m in self._mons() if m.left <= l < m.left + m.width and m.top <= t < m.top + m.height), None)
        if mon is None:
            return None
        f = self._frame(mon)
        if f is None:
            return None
        x0, y0 = max(0, l - mon.left), max(0, t - mon.top)
        x1, y1 = min(f.shape[1], l - mon.left + w), min(f.shape[0], t - mon.top + h)
        return np.ascontiguousarray(f[y0:y1, x0:x1]) if x1 - x0 > 1 and y1 - y0 > 1 else None

    def probe_black(self):
        for f in self._last.values():
            return bool(f[::16, ::16].mean() < 2.0 and f[::16, ::16].std() < 1.0)
        return None

    def close(self) -> None:
        self._sess.clear()
        self._last.clear()
