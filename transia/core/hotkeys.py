"""Global hotkeys: parsing, conflict detection and a Win32 ``RegisterHotKey`` backend.

Design notes
* RegisterHotKey is bound to the thread that registers it AND pumps messages, so one dedicated
  thread owns registration; other threads send it commands through a queue.
* ``MOD_NOREPEAT`` stops a held key from firing dozens of times.
* A key already owned by another program makes registration fail: that is reported per
  action ("taken"), never silently ignored.
* The backend is injectable, so everything except the final ctypes calls is unit-tested.
"""
from __future__ import annotations

import queue
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Protocol

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
_MOD_NAMES = [("Ctrl", MOD_CONTROL), ("Alt", MOD_ALT), ("Shift", MOD_SHIFT), ("Win", MOD_WIN)]
_MOD_ALIASES = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win", "windows": "Win",
                "meta": "Win", "super": "Win", "cmd": "Win"}

_NAMED = {"space": 0x20, "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "backspace": 0x08,
          "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21,
          "pgup": 0x21, "pagedown": 0x22, "pgdown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
          "pause": 0x13, "printscreen": 0x2C, "scrolllock": 0x91}
_PUNCT = {"`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC,
          ".": 0xBE, "/": 0xBF}
_CANON_NAME = {0x20: "Space", 0x0D: "Enter", 0x1B: "Esc", 0x09: "Tab", 0x08: "Backspace", 0x2D: "Insert",
               0x2E: "Delete", 0x24: "Home", 0x23: "End", 0x21: "PageUp", 0x22: "PageDown", 0x25: "Left",
               0x26: "Up", 0x27: "Right", 0x28: "Down", 0x13: "Pause", 0x2C: "PrintScreen", 0x91: "ScrollLock"}
_CANON_NAME.update({v: k for k, v in _PUNCT.items()})


@dataclass(frozen=True)
class Hotkey:
    mods: int
    vk: int

    @property
    def text(self) -> str:
        parts = [n for n, m in _MOD_NAMES if self.mods & m]
        if 0x30 <= self.vk <= 0x39 or 0x41 <= self.vk <= 0x5A:
            key = chr(self.vk)
        elif 0x70 <= self.vk <= 0x87:
            key = f"F{self.vk - 0x6F}"
        elif 0x60 <= self.vk <= 0x69:
            key = f"Num{self.vk - 0x60}"
        else:
            key = _CANON_NAME.get(self.vk, f"VK{self.vk:02X}")
        return "+".join(parts + [key])


def parse_hotkey(text: str) -> Hotkey:
    """'ctrl + alt + t' -> Hotkey(Ctrl|Alt, 'T'). Raises ValueError with a Persian message."""
    parts = [p.strip() for p in (text or "").replace(" ", "").split("+") if p.strip()]
    if text and text.strip().endswith("+"):
        parts.append("+")
    if not parts:
        raise ValueError("میانبر خالی است.")
    mods, key = 0, None
    for p in parts:
        low = p.lower()
        if low in _MOD_ALIASES:
            mods |= dict(_MOD_NAMES)[_MOD_ALIASES[low]]
        elif key is not None:
            raise ValueError("فقط یک کلید اصلی مجاز است.")
        else:
            key = p
    if key is None:
        raise ValueError("کلید اصلی انتخاب نشده است.")
    low = key.lower()
    if len(key) == 1 and key.isalnum() and key.isascii():
        vk = ord(key.upper())
    elif low.startswith("f") and low[1:].isdigit() and 1 <= int(low[1:]) <= 24:
        vk = 0x6F + int(low[1:])
    elif low.startswith("num") and low[3:].isdigit() and 0 <= int(low[3:]) <= 9:
        vk = 0x60 + int(low[3:])
    elif low in _NAMED:
        vk = _NAMED[low]
    elif key in _PUNCT:
        vk = _PUNCT[key]
    else:
        raise ValueError(f"کلید «{key}» پشتیبانی نمی‌شود.")
    is_fkey = 0x70 <= vk <= 0x87
    if mods == 0 and not is_fkey:
        raise ValueError("میانبر باید دست‌کم یک کلید Ctrl/Alt/Shift/Win داشته باشد (یا یک کلید F).")
    return Hotkey(mods, vk)


def normalize(text: str) -> str:
    return parse_hotkey(text).text


def find_conflicts(bindings: dict[str, str]) -> dict[str, list[str]]:
    """{action: [other actions with the same combination]} for every clash; invalid ones are ignored here."""
    seen: dict[Hotkey, list[str]] = {}
    for action, text in bindings.items():
        try:
            seen.setdefault(parse_hotkey(text), []).append(action)
        except ValueError:
            continue
    return {a: [o for o in acts if o != a] for acts in seen.values() if len(acts) > 1 for a in acts}


class HotkeyApi(Protocol):
    def register(self, hid: int, hk: Hotkey) -> bool: ...
    def unregister(self, hid: int) -> None: ...
    def poll(self) -> list[int]: ...
    def close(self) -> None: ...


class Win32HotkeyApi:                                           # pragma: no cover - Windows only
    WM_HOTKEY, PM_REMOVE = 0x0312, 0x0001

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt
        self.ct, self.wt = ctypes, wt
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.u.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
        self.u.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
        self.u.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
        self.msg = wt.MSG()

    def register(self, hid, hk):
        return bool(self.u.RegisterHotKey(None, hid, hk.mods | MOD_NOREPEAT, hk.vk))

    def unregister(self, hid):
        self.u.UnregisterHotKey(None, hid)

    def poll(self):
        out = []
        while self.u.PeekMessageW(self.ct.byref(self.msg), None, self.WM_HOTKEY, self.WM_HOTKEY, self.PM_REMOVE):
            out.append(int(self.msg.wParam))
        return out

    def close(self):
        pass


class HotkeyManager:
    """Owns the hotkey thread. ``set_bindings`` is callable from any thread and returns per-action status."""

    def __init__(self, dispatch: Callable[[str], None], api_factory: Callable[[], HotkeyApi] | None = None,
                 poll_interval: float = 0.02):
        self._dispatch = dispatch
        self._factory = api_factory or Win32HotkeyApi
        self._cmds: queue.Queue = queue.Queue()
        self._ids: dict[str, int] = {}
        self._by_id: dict[int, str] = {}
        self._next_id = 1
        self._interval = poll_interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="transia-hotkeys", daemon=True)
        self._started = False
        self.last_status: dict[str, str] = {}

    def start(self) -> None:
        if not self._started:
            self._started = True
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._started:
            self._thread.join(timeout=2)

    def set_bindings(self, bindings: dict[str, str], timeout: float = 3.0) -> dict[str, str]:
        """-> {action: 'ok' | 'invalid: ...' | 'conflict: <other>' | 'taken'}. Blocks until applied."""
        status: dict[str, str] = {}
        valid: dict[str, Hotkey] = {}
        for action, text in bindings.items():
            try:
                valid[action] = parse_hotkey(text)
            except ValueError as exc:
                status[action] = f"invalid: {exc}"
        clashes = find_conflicts({a: h.text for a, h in valid.items()})
        for a in clashes:
            status[a] = "conflict: " + ", ".join(clashes[a])
            valid.pop(a, None)
        done, result = threading.Event(), {}
        self._cmds.put((valid, done, result))
        self.start()
        if not done.wait(timeout):
            for a in valid:
                status.setdefault(a, "taken")
        else:
            status.update(result)
        self.last_status = status
        return status

    # ---- hotkey thread ----------------------------------------------------------------
    def _run(self) -> None:
        api = self._factory()                                  # created ON this thread (message queue owner)
        try:
            while not self._stop.is_set():
                try:
                    while True:
                        self._apply(api, *self._cmds.get_nowait())
                except queue.Empty:
                    pass
                for hid in api.poll():
                    action = self._by_id.get(hid)
                    if action:
                        try:
                            self._dispatch(action)
                        except Exception:
                            pass                               # a failing handler must not kill the hotkey thread
                time.sleep(self._interval)
        finally:
            for hid in list(self._by_id):
                api.unregister(hid)
            api.close()

    def _apply(self, api: HotkeyApi, wanted: dict[str, Hotkey], done: threading.Event, result: dict) -> None:
        for hid in list(self._by_id):
            api.unregister(hid)
        self._ids.clear()
        self._by_id.clear()
        for action, hk in wanted.items():
            hid = self._next_id
            self._next_id += 1
            if api.register(hid, hk):
                self._ids[action], self._by_id[hid] = hid, action
                result[action] = "ok"
            else:
                result[action] = "taken"                       # another program already owns this combination
        done.set()
