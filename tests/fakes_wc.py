"""A fake ``windows_capture`` module with the SAME surface as the real 2.0.1 package
(WindowsCapture + @event + start_free_threaded, DxgiDuplicationSession), so the glue code
is exercised without Windows."""
import threading
import time

import numpy as np


class _Frame:
    def __init__(self, buf):
        self.frame_buffer = buf


class _Control:
    def __init__(self, owner):
        self.owner = owner

    def stop(self):
        self.owner.stopped = True

    def wait(self):
        if self.owner.thread:
            self.owner.thread.join(timeout=1)

    def is_finished(self):
        return self.owner.stopped


class FakeWindowsCapture:
    instances = []
    frame_for = staticmethod(lambda kw: np.zeros((100, 200, 4), np.uint8))     # override per test
    fail_start = False

    def __init__(self, cursor_capture=True, draw_border=None, secondary_window=None, minimum_update_interval=None,
                 dirty_region=None, monitor_index=None, window_name=None, window_hwnd=None):
        self.kw = dict(cursor_capture=cursor_capture, draw_border=draw_border, minimum_update_interval=minimum_update_interval,
                       monitor_index=monitor_index, window_hwnd=window_hwnd)
        self.frame_handler = self.closed_handler = None
        self.stopped, self.thread = False, None
        FakeWindowsCapture.instances.append(self)

    def event(self, handler):
        assert handler.__name__ in ("on_frame_arrived", "on_closed")           # same rule as the real library
        if handler.__name__ == "on_frame_arrived":
            self.frame_handler = handler
        else:
            self.closed_handler = handler
        return handler

    def start_free_threaded(self):
        if FakeWindowsCapture.fail_start:
            raise RuntimeError("start failed")
        assert self.frame_handler and self.closed_handler

        def run():
            while not self.stopped:
                self.frame_handler(_Frame(FakeWindowsCapture.frame_for(self.kw)), None)
                time.sleep(0.01)
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        return _Control(self)

    def close_from_os(self):
        self.stopped = True
        self.closed_handler()


class _DxFrame:
    def __init__(self, bgr):
        self._bgr = bgr

    def to_bgr(self):
        return self._bgr[..., :3]


class FakeDxgiSession:
    instances = []
    frames = []             # queue of frames or exceptions or None

    def __init__(self, monitor_index=None):
        self.monitor_index, self.recreated = monitor_index, 0
        FakeDxgiSession.instances.append(self)

    def acquire_frame(self, timeout_ms=16):
        if not FakeDxgiSession.frames:
            return None
        item = FakeDxgiSession.frames.pop(0)
        if isinstance(item, Exception):
            raise item
        return None if item is None else _DxFrame(item)

    def recreate(self):
        self.recreated += 1


def make_module():
    import types
    m = types.ModuleType("windows_capture")
    FakeWindowsCapture.instances.clear()
    FakeDxgiSession.instances.clear()
    FakeDxgiSession.frames = []
    FakeWindowsCapture.fail_start = False
    m.WindowsCapture, m.DxgiDuplicationSession = FakeWindowsCapture, FakeDxgiSession
    return m
