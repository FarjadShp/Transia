"""Win32 helpers (ctypes). Importable everywhere; the calls only work on Windows.

Same approach the reference game-translator uses for window capture: ask DWM for the
*extended frame bounds* (the visible window rectangle, without the invisible resize
border) and map the client area into the captured frame.
"""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

Rect = tuple[int, int, int, int]            # left, top, width, height

DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    exe: str
    area: int


def pick_window(windows: list[WindowInfo], title: str = "", exe: str = "") -> WindowInfo | None:
    """Pure matching logic: case-insensitive substring on title, exact (case-insens.) on exe name.
    Several matches -> the largest window (a game's main window beats its launcher/tooltips)."""
    t, e = title.strip().casefold(), exe.strip().casefold()
    if not t and not e:
        return None
    hits = [w for w in windows
            if (not t or t in w.title.casefold()) and (not e or w.exe.casefold() == e)]
    return max(hits, key=lambda w: w.area) if hits else None


class _Win:
    """Lazy ctypes bindings with explicit 64-bit-safe signatures."""

    def __init__(self):
        from ctypes import wintypes as wt
        self.wt = wt
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.dwm = ctypes.WinDLL("dwmapi")
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u, k = self.user32, self.k32
        u.IsWindow.argtypes = [wt.HWND]
        u.IsWindowVisible.argtypes = [wt.HWND]
        u.IsIconic.argtypes = [wt.HWND]
        u.GetWindowTextLengthW.argtypes = [wt.HWND]
        u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        self.EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        u.EnumWindows.argtypes = [self.EnumProc, wt.LPARAM]
        k.OpenProcess.restype = wt.HANDLE
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        k.CloseHandle.argtypes = [wt.HANDLE]
        self.dwm.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]


_win: _Win | None = None


def _w() -> _Win:
    global _win
    if sys.platform != "win32":
        raise NotImplementedError("Win32 API فقط روی ویندوز در دسترس است.")
    if _win is None:
        _win = _Win()
    return _win


def is_window(hwnd: int) -> bool:
    return bool(_w().user32.IsWindow(hwnd))


def is_minimized(hwnd: int) -> bool:
    return bool(_w().user32.IsIconic(hwnd))


def _exe_of(w: _Win, hwnd: int) -> str:
    pid = w.wt.DWORD()
    w.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = w.k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), w.wt.DWORD(1024)
        if w.k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        w.k32.CloseHandle(h)


def frame_bounds(hwnd: int) -> Rect | None:
    """Visible window rectangle in physical pixels (DWM extended frame bounds)."""
    w = _w()
    r = w.wt.RECT()
    if w.dwm.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        if not w.user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def client_rect(hwnd: int) -> Rect | None:
    """Client area (what the game draws into) in virtual-desktop physical pixels."""
    w = _w()
    r = w.wt.RECT()
    if not w.user32.GetClientRect(hwnd, ctypes.byref(r)):
        return None
    pt = w.wt.POINT(0, 0)
    if not w.user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        return None
    cw, ch = r.right - r.left, r.bottom - r.top
    return (pt.x, pt.y, cw, ch) if cw > 0 and ch > 0 else None


def list_windows() -> list[WindowInfo]:
    """Visible, titled, non-cloaked top-level windows (for the window picker)."""
    w = _w()
    out: list[WindowInfo] = []

    def cb(hwnd, _):
        try:
            if not w.user32.IsWindowVisible(hwnd):
                return True
            n = w.user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            cloaked = ctypes.c_int(0)
            w.dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if cloaked.value:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            w.user32.GetWindowTextW(hwnd, buf, n + 1)
            fb = frame_bounds(hwnd)
            area = fb[2] * fb[3] if fb else 0
            if area > 0:
                out.append(WindowInfo(int(hwnd), buf.value, _exe_of(w, hwnd), area))
        except Exception:
            pass                                    # one odd window must never break enumeration
        return True

    w.user32.EnumWindows(w.EnumProc(cb), 0)
    return out


def find_window(title: str = "", exe: str = "") -> WindowInfo | None:
    return pick_window(list_windows(), title, exe)


class Win32Api:
    """Injectable facade so capture code can be tested without Windows."""
    is_window = staticmethod(is_window)
    is_minimized = staticmethod(is_minimized)
    frame_bounds = staticmethod(frame_bounds)
    client_rect = staticmethod(client_rect)
    find_window = staticmethod(find_window)
