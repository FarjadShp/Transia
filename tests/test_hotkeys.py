import threading
import time

import pytest

from transia.core.hotkeys import (Hotkey, HotkeyManager, MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, find_conflicts,
                                  normalize, parse_hotkey)


def test_parse_and_canonical_form():
    assert parse_hotkey("ctrl+alt+t") == Hotkey(MOD_CONTROL | MOD_ALT, ord("T"))
    assert normalize("  alt + CTRL + t ") == "Ctrl+Alt+T"
    assert normalize("Win+Shift+f9") == "Shift+Win+F9"
    assert parse_hotkey("F8").vk == 0x77 and parse_hotkey("F8").mods == 0
    assert normalize("ctrl+space") == "Ctrl+Space" and normalize("ctrl+/") == "Ctrl+/" and normalize("ctrl+num5") == "Ctrl+Num5"
    assert normalize("Ctrl+Alt+PgUp") == "Ctrl+Alt+PageUp"


@pytest.mark.parametrize("bad", ["", "ctrl", "a", "ctrl+a+b", "ctrl+é", "ctrl+f25", "ctrl+wat"])
def test_invalid_hotkeys_rejected_with_message(bad):
    with pytest.raises(ValueError) as e:
        parse_hotkey(bad)
    assert str(e.value)


def test_roundtrip_every_default():
    from transia.core.config import DEFAULTS
    for action, text in DEFAULTS["hotkeys"].items():
        assert normalize(text) == text, action


def test_conflict_detection_is_order_and_case_insensitive():
    c = find_conflicts({"a": "Ctrl+Alt+T", "b": "alt+ctrl+t", "c": "Ctrl+Alt+R", "bad": "zzz"})
    assert c == {"a": ["b"], "b": ["a"]}
    assert find_conflicts({"a": "F1", "b": "F2"}) == {}


class FakeApi:
    def __init__(self, taken=()):
        self.taken, self.registered, self.pending, self.closed = set(taken), {}, [], False

    def register(self, hid, hk):
        if hk.text in self.taken:
            return False
        self.registered[hid] = hk
        return True

    def unregister(self, hid):
        self.registered.pop(hid, None)

    def poll(self):
        out, self.pending = self.pending, []
        return out

    def close(self):
        self.closed = True


def make(taken=()):
    api, fired = FakeApi(taken), []
    m = HotkeyManager(fired.append, api_factory=lambda: api, poll_interval=0.005)
    return m, api, fired


def wait_for(cond, t=1.0):
    end = time.time() + t
    while time.time() < end and not cond():
        time.sleep(0.005)
    return cond()


def test_registers_dispatches_and_reports_status():
    m, api, fired = make(taken={"Ctrl+Alt+O"})
    st = m.set_bindings({"toggle": "Ctrl+Alt+T", "once": "Ctrl+Alt+O", "bad": "xx", "dup1": "Ctrl+Alt+H", "dup2": "alt+ctrl+h"})
    assert st["toggle"] == "ok" and st["once"] == "taken" and st["bad"].startswith("invalid")
    assert st["dup1"].startswith("conflict") and st["dup2"].startswith("conflict")
    assert [h.text for h in api.registered.values()] == ["Ctrl+Alt+T"]
    hid = next(iter(api.registered))
    api.pending = [hid]
    assert wait_for(lambda: fired == ["toggle"])
    m.stop()
    assert api.closed and not api.registered                       # unregistered on shutdown


def test_rebinding_replaces_old_registrations():
    m, api, fired = make()
    m.set_bindings({"a": "Ctrl+Alt+A"})
    m.set_bindings({"a": "Ctrl+Alt+B", "b": "Ctrl+Shift+C"})
    assert sorted(h.text for h in api.registered.values()) == ["Ctrl+Alt+B", "Ctrl+Shift+C"]
    m.stop()


def test_handler_exception_does_not_kill_thread():
    api, calls = FakeApi(), []

    def dispatch(a):
        calls.append(a)
        raise RuntimeError("boom")
    m = HotkeyManager(dispatch, api_factory=lambda: api, poll_interval=0.005)
    m.set_bindings({"a": "Ctrl+Alt+A"})
    hid = next(iter(api.registered))
    api.pending = [hid]
    assert wait_for(lambda: len(calls) == 1)
    api.pending = [hid]
    assert wait_for(lambda: len(calls) == 2)
    m.stop()
