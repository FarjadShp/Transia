"""Win32 window tweaks for the overlay. Every function is a harmless no-op off Windows.

Why native calls: Qt flags alone do not guarantee click-through + no-activate + topmost over
borderless games, and Qt positions in logical units while our rectangles are physical pixels
(mixed-DPI monitors). SetWindowPos takes physical pixels directly.
"""
from __future__ import annotations

import ctypes
import sys

GWL_EXSTYLE = -20
WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x8, 0x20, 0x80, 0x80000, 0x08000000
HWND_TOPMOST = -1
SWP_NOACTIVATE, SWP_SHOWWINDOW, SWP_NOSENDCHANGING = 0x0010, 0x0040, 0x0400
WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x0, 0x11
ON_WINDOWS = sys.platform == "win32"


def _u():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.GetWindowLongPtrW.restype, u.GetWindowLongPtrW.argtypes = ctypes.c_ssize_t, [ctypes.c_void_p, ctypes.c_int]
    u.SetWindowLongPtrW.restype, u.SetWindowLongPtrW.argtypes = ctypes.c_ssize_t, [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    u.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    return u


def make_overlay_window(hwnd: int) -> bool:
    """Click-through, never takes focus, hidden from Alt-Tab/taskbar."""
    if not ON_WINDOWS:
        return False
    u = _u()
    style = u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)
    return True


def move_topmost(hwnd: int, x: int, y: int, w: int, h: int) -> bool:
    """Place in PHYSICAL pixels, above other topmost windows, without stealing focus."""
    if not ON_WINDOWS:
        return False
    return bool(_u().SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW))


def exclude_from_capture(hwnd: int, on: bool) -> bool:
    """With ``on`` the window is invisible to every capture API (WGC, DXGI, GDI): the OCR can never
    read our own translation. Needs Windows 10 2004+. Off => visible in OBS/recordings."""
    if not ON_WINDOWS:
        return False
    return bool(_u().SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if on else WDA_NONE))
