from __future__ import annotations

import sys
from abc import ABC, abstractmethod

import numpy as np

from ..core.regions import Monitor

Rect = tuple[int, int, int, int]       # left, top, width, height — virtual-desktop physical pixels


class CaptureError(Exception):
    """Capture failed. Transient unless it is a WindowGone."""


class WindowGone(CaptureError):
    """The target window closed / cannot be found: nothing to switch to, the user must act."""


class CaptureBackend(ABC):
    name = ""

    @abstractmethod
    def grab(self, rect: Rect) -> np.ndarray | None:
        """BGR uint8 HxWx3 of the rectangle, or None if there is no new frame."""

    def monitors(self) -> list[Monitor]:  # pragma: no cover - platform specific
        return []

    @property
    def active(self) -> str:
        """Name of the method currently producing frames (shown in the UI)."""
        return self.name

    def configure(self, mode: str, window_title: str, window_exe: str) -> None:
        """Apply capture settings (no-op for backends that have none)."""

    def client_rect(self) -> Rect | None:
        """Desktop-pixel rectangle of the captured window's client area (window backends only)."""
        return None

    def probe_black(self) -> bool | None:
        """True if the whole surface looks black, None if unknown. Used to detect 'API cannot see this game'."""
        return None

    def close(self) -> None:
        pass


def is_black(frame: np.ndarray, threshold: float = 2.0) -> bool:
    """A capture that is (almost) uniformly black usually means the API cannot see
    that surface (exclusive fullscreen, protected content). The caller falls back."""
    return frame is None or float(frame.mean()) < threshold and float(frame.std()) < 1.0


def enable_dpi_awareness() -> None:
    """Per-monitor-v2 DPI awareness so coordinates are physical pixels. Qt6 already does this;
    call it first in command-line tools."""
    if sys.platform != "win32":
        return
    import ctypes
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
