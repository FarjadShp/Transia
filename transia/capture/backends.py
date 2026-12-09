"""Capture selection. Capture ONLY — nothing is ever injected into a game.

Chains (first working wins; a backend that errors or keeps seeing a black surface is
skipped, and the chain wraps around):

  window target : wgc-window -> dxgi -> wgc-monitor -> mss     (+ client rect follows the window)
  screen        : wgc-monitor -> dxgi -> mss

``wgc-window`` is preferred because the overlay is never part of that picture.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import numpy as np

from ..core.regions import Monitor
from .base import CaptureBackend, CaptureError, Rect, WindowGone

log = logging.getLogger("transia.capture")


class MonitorSource:
    """Live monitor geometry (physical pixels). Re-enumerated every ``ttl`` seconds because a
    game switching display mode changes it, and mss caches its list per instance."""

    def __init__(self, ttl: float = 2.0, clock: Callable[[], float] = time.monotonic, enumerate_fn=None):
        self.ttl, self._clock, self._enum = ttl, clock, enumerate_fn or self._enum_mss
        self._cache: list[Monitor] = []
        self._at = -1e9
        self._lock = threading.Lock()

    @staticmethod
    def _enum_mss() -> list[Monitor]:
        try:
            import mss
        except ImportError as exc:
            raise CaptureError("بسته‌ی mss نصب نیست (pip install mss).") from exc
        with (getattr(mss, "MSS", None) or mss.mss)() as sct:
            return [Monitor(i, m["left"], m["top"], m["width"], m["height"]) for i, m in enumerate(sct.monitors[1:])]

    def __call__(self) -> list[Monitor]:
        with self._lock:
            now = self._clock()
            if now - self._at > self.ttl or not self._cache:
                self._cache, self._at = self._enum(), now
            return self._cache

    def refresh(self) -> None:
        self._at = -1e9


class MssBackend(CaptureBackend):
    """GDI/BitBlt through ``mss``: simplest and most compatible, last in every chain."""
    name = "mss"

    def __init__(self, monitors: Callable[[], list[Monitor]] | None = None):
        try:
            import mss
        except ImportError as exc:
            raise CaptureError("بسته‌ی mss نصب نیست (pip install mss).") from exc
        self._mss_mod = mss
        self._local = threading.local()                       # mss handles are per-thread
        self._mons = monitors or MonitorSource()

    def _sct(self):
        if not hasattr(self._local, "sct"):
            self._local.sct = (getattr(self._mss_mod, "MSS", None) or self._mss_mod.mss)()
        return self._local.sct

    def monitors(self) -> list[Monitor]:
        return self._mons()

    def grab(self, rect: Rect):
        l, t, w, h = rect
        shot = self._sct().grab({"left": l, "top": t, "width": w, "height": h})
        return np.ascontiguousarray(np.asarray(shot)[:, :, :3])       # BGRA -> BGR


class CaptureManager(CaptureBackend):
    name = "auto"

    def __init__(self, mode: str = "auto", window_title: str = "", window_exe: str = "", *,
                 winapi=None, wc=None, monitors: Callable[[], list[Monitor]] | None = None,
                 factories: dict[str, Callable[[], CaptureBackend]] | None = None,
                 clock: Callable[[], float] = time.monotonic, black_limit: int = 5,
                 probe_every: float = 2.0, window_lookup_every: float = 1.0, min_interval_ms: int = 100):
        self.mode, self.title, self.exe = mode, window_title, window_exe
        self._clock, self.black_limit, self.probe_every = clock, black_limit, probe_every
        self._lookup_every = window_lookup_every
        self._mons = monitors or MonitorSource(clock=clock)
        self._api, self._wc, self._interval = winapi, wc, min_interval_ms
        self._hwnd: int | None = None
        self._next_lookup = 0.0
        self._factories = factories or {}
        self._chain: list[str] = []
        self._i = 0
        self._cur: CaptureBackend | None = None
        self._blacks, self._next_probe, self._errors = 0, 0.0, 0
        self.notes: list[str] = []
        self._build_chain_for(self._wants_window())

    # ---- target window ----------------------------------------------------------------
    def _wants_window(self) -> bool:
        return self.mode in ("auto", "window") and bool(self.title or self.exe)

    def _api_(self):
        if self._api is None:
            from . import winutil
            self._api = winutil.Win32Api
        return self._api

    def _find_hwnd(self) -> int | None:
        now = self._clock()
        if self._hwnd is not None and self._api_().is_window(self._hwnd):
            return self._hwnd
        if now < self._next_lookup:
            return None
        self._next_lookup = now + self._lookup_every
        w = self._api_().find_window(self.title, self.exe)
        self._hwnd = w.hwnd if w else None
        return self._hwnd

    def configure(self, mode: str, window_title: str = "", window_exe: str = "") -> None:
        """Apply new capture settings at runtime. Does nothing (no restart!) when nothing changed."""
        if (mode, window_title, window_exe) == (self.mode, self.title, self.exe):
            return
        self._close_current()
        self.mode, self.title, self.exe, self._hwnd, self._next_lookup = mode, window_title, window_exe, None, 0.0
        self._build_chain_for(self._wants_window())

    def set_target(self, title: str = "", exe: str = "") -> None:
        self.configure(self.mode, title, exe)

    # ---- chain ------------------------------------------------------------------------
    def _build_chain_for(self, window: bool) -> None:
        self._chain = (["wgc-window", "dxgi", "wgc-monitor", "mss"] if window else ["wgc-monitor", "dxgi", "mss"])
        self._i, self._blacks = 0, 0

    def _make(self, kind: str) -> CaptureBackend:
        if kind in self._factories:
            return self._factories[kind]()
        from . import wgc
        if kind == "wgc-window":
            hwnd = self._find_hwnd()
            if hwnd is None:
                raise WindowGone("پنجره‌ی بازی پیدا نشد. بازی را باز کنید یا پنجره را دوباره انتخاب کنید.")
            return wgc.WgcWindowBackend(self._api_(), hwnd, wc=self._wc, min_interval_ms=self._interval)
        if kind == "wgc-monitor":
            return wgc.WgcMonitorBackend(self._mons, wc=self._wc, min_interval_ms=self._interval)
        if kind == "dxgi":
            return wgc.DxgiBackend(self._mons, wc=self._wc)
        return MssBackend(self._mons)

    def _backend(self) -> CaptureBackend:
        if self._cur is not None:
            return self._cur
        tried = 0
        while tried < len(self._chain):
            kind = self._chain[self._i]
            try:
                self._cur = self._make(kind)
                self._errors = 0
                return self._cur
            except WindowGone:
                raise
            except Exception as exc:                          # library missing, init failure ...
                self._note(f"{kind}: {exc}")
                self._i, tried = (self._i + 1) % len(self._chain), tried + 1
        raise CaptureError("هیچ روش capture در دسترس نیست. " + " | ".join(self.notes[-3:]))

    def _close_current(self) -> None:
        if self._cur is not None:
            try:
                self._cur.close()
            except Exception:
                pass
            self._cur = None

    def _advance(self, why: str) -> None:
        self._note(f"{self.active} رد شد: {why}")
        self._close_current()
        self._i = (self._i + 1) % len(self._chain)
        self._blacks = self._errors = 0

    def _note(self, msg: str) -> None:
        log.warning(msg)
        self.notes = (self.notes + [msg])[-10:]

    @property
    def active(self) -> str:
        return self._chain[self._i] if self._chain else ""

    # ---- CaptureBackend API --------------------------------------------------------------
    def monitors(self) -> list[Monitor]:
        return self._mons()

    def client_rect(self) -> Rect | None:
        if self.active != "wgc-window" and not self._wants_window():
            return None
        hwnd = self._find_hwnd()
        if hwnd is None:
            return None
        api = self._api_()
        if api.is_minimized(hwnd):
            return None
        return api.client_rect(hwnd)

    def grab(self, rect: Rect):
        be = self._backend()
        try:
            frame = be.grab(rect)
        except WindowGone:
            self._close_current()
            raise
        except Exception as exc:
            self._errors += 1
            if self._errors >= 2:
                self._advance(str(exc))
            raise CaptureError(str(exc)) from exc
        self._errors = 0
        self._probe(be)
        return frame

    def _probe(self, be: CaptureBackend) -> None:
        now = self._clock()
        if now < self._next_probe:
            return
        self._next_probe = now + self.probe_every
        try:
            black = be.probe_black()
        except Exception:
            black = None
        if black is None:
            return
        self._blacks = self._blacks + 1 if black else 0
        if self._blacks >= self.black_limit:
            self._advance("تصویر سیاه (این روش بازی را نمی‌بیند)")

    def close(self) -> None:
        self._close_current()


def create_backend(settings) -> CaptureManager:
    """Build from settings: capture.mode ('auto'|'window'|'screen'), capture.window_title, capture.window_exe."""
    return CaptureManager(settings.get("capture.mode", "auto"), settings.get("capture.window_title", ""),
                          settings.get("capture.window_exe", ""))
