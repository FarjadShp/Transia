import time

import numpy as np
import pytest

from tests.fakes_wc import FakeDxgiSession, FakeWindowsCapture, make_module
from transia.capture.backends import CaptureManager, MonitorSource
from transia.capture.base import CaptureError, WindowGone, is_black
from transia.capture.wgc import DxgiBackend, WgcMonitorBackend, WgcWindowBackend, crop_bgr
from transia.capture.winutil import WindowInfo, pick_window
from transia.core.regions import Monitor, Region, region_from_client, resolve

MON = [Monitor(0, 0, 0, 1920, 1080)]


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Api:
    """Fake Win32: window at (100,50) size 1000x640 visible frame, client area offset by a 31px title bar."""

    def __init__(self):
        self.alive, self.minimized = True, False
        self.fb = (100, 50, 1000, 640)
        self.client = (101, 81, 998, 608)
        self.found = WindowInfo(42, "My Game", "game.exe", 640000)

    def is_window(self, h): return self.alive
    def is_minimized(self, h): return self.minimized
    def frame_bounds(self, h): return self.fb
    def client_rect(self, h): return self.client
    def find_window(self, title="", exe=""): return self.found if self.alive else None


def window_frame(marker=(300, 200, 40, 20)):
    f = np.full((640, 1000, 4), (30, 20, 10, 255), np.uint8)
    x, y, w, h = marker                      # marker in FRAME coordinates, pure white
    f[y:y + h, x:x + w] = 255
    return f


def wait_frame(be, rect, tries=100):
    for _ in range(tries):
        f = be.grab(rect)
        if f is not None:
            return f
        time.sleep(0.01)
    raise AssertionError("no frame")


# ---------------- pure helpers --------------------------------------------------------------
def test_pick_window_rules():
    ws = [WindowInfo(1, "Launcher - Game", "launcher.exe", 100), WindowInfo(2, "Game", "game.exe", 5000),
          WindowInfo(3, "Notes", "notepad.exe", 900)]
    assert pick_window(ws, title="game").hwnd == 2                      # largest match wins
    assert pick_window(ws, exe="LAUNCHER.EXE").hwnd == 1
    assert pick_window(ws, title="game", exe="launcher.exe").hwnd == 1
    assert pick_window(ws, title="nothing") is None and pick_window(ws) is None


def test_crop_bgr():
    f = np.zeros((100, 200, 4), np.uint8)
    f[10:20, 30:60] = (1, 2, 3, 255)
    c = crop_bgr(f, (30, 10, 30, 10))
    assert c.shape == (10, 30, 3) and c.flags["C_CONTIGUOUS"] and tuple(c[0, 0]) == (1, 2, 3)
    assert crop_bgr(f, (190, 90, 50, 50)).shape == (10, 10, 3)           # clamped
    assert crop_bgr(f, (500, 500, 10, 10)) is None and crop_bgr(f, (0, 0, 1, 1)) is None


def test_is_black():
    assert is_black(np.zeros((10, 10, 3), np.uint8)) and not is_black(np.full((10, 10, 3), 90, np.uint8))


# ---------------- WGC window ----------------------------------------------------------------
def test_window_backend_maps_client_region_into_the_frame():
    wc, api = make_module(), Api()
    FakeWindowsCapture.frame_for = staticmethod(lambda kw: window_frame((300, 200, 40, 20)))
    be = WgcWindowBackend(api, 42, wc=wc, min_interval_ms=50)
    # marker sits at frame (300,200); in desktop coordinates that is (100+300, 50+200) = (400, 250)
    f = wait_frame(be, (390, 240, 80, 50))
    assert f.shape == (50, 80, 3) and f.dtype == np.uint8
    assert (f[10:30, 10:50] == 255).all() and (f[0:5] == (30, 20, 10)).all()     # BGR, exact placement
    kw = FakeWindowsCapture.instances[0].kw
    assert kw["window_hwnd"] == 42 and kw["monitor_index"] is None and kw["draw_border"] is False \
        and kw["cursor_capture"] is False and kw["minimum_update_interval"] == 50
    be.close()


def test_window_backend_follows_window_move_and_handles_minimize():
    wc, api = make_module(), Api()
    FakeWindowsCapture.frame_for = staticmethod(lambda kw: window_frame((300, 200, 40, 20)))
    be = WgcWindowBackend(api, 42, wc=wc)
    wait_frame(be, (390, 240, 80, 50))
    api.fb = (200, 150, 1000, 640)                                      # window moved by (+100,+100)
    f = be.grab((490, 340, 80, 50))
    assert (f[10:30, 10:50] == 255).all()
    api.minimized = True
    assert be.grab((490, 340, 80, 50)) is None and be.client_rect() is None
    api.minimized = False
    assert be.client_rect() == api.client
    be.close()


def test_window_backend_scales_when_frame_and_bounds_differ():
    wc, api = make_module(), Api()
    FakeWindowsCapture.frame_for = staticmethod(lambda kw: window_frame((300, 200, 40, 20)))
    api.fb = (100, 50, 500, 320)                                       # bounds half the frame size (DPI mismatch)
    be = WgcWindowBackend(api, 42, wc=wc)
    f = wait_frame(be, (250, 150, 20, 10))                              # (250-100)*2, (150-50)*2 = frame (300,200), size (40,20)
    assert f.shape[:2] == (20, 40) and (f == 255).all()
    be.close()


def test_window_backend_restart_with_backoff_and_window_gone():
    wc, api, clk = make_module(), Api(), Clock()
    FakeWindowsCapture.frame_for = staticmethod(lambda kw: window_frame())
    be = WgcWindowBackend(api, 42, wc=wc, clock=clk, retry_s=1.5)
    wait_frame(be, (390, 240, 80, 50))
    FakeWindowsCapture.instances[0].close_from_os()                    # OS closed the session
    wait_frame(be, (390, 240, 80, 50))                                 # first failure: restarts immediately
    assert len(FakeWindowsCapture.instances) == 2
    FakeWindowsCapture.instances[1].close_from_os()                    # it dies again right away
    with pytest.raises(CaptureError) as e:
        be.grab((390, 240, 80, 50))
    assert not isinstance(e.value, WindowGone) and len(FakeWindowsCapture.instances) == 2   # back-off: no hammering
    clk.t += 2
    assert wait_frame(be, (390, 240, 80, 50)) is not None
    assert len(FakeWindowsCapture.instances) == 3
    api.alive = False
    FakeWindowsCapture.instances[-1].close_from_os()
    clk.t += 2
    with pytest.raises(WindowGone):
        be.grab((390, 240, 80, 50))
    be.close()


# ---------------- WGC monitor -----------------------------------------------------------------
def test_monitor_backend_verifies_index_by_frame_size():
    two = [Monitor(0, 0, 0, 1920, 1080), Monitor(1, 1920, 0, 2560, 1440)]
    wc = make_module()
    # the library's index 1 is actually the 2560x1440 one -> must be detected and the other index used
    FakeWindowsCapture.frame_for = staticmethod(
        lambda kw: np.zeros((1440, 2560, 4), np.uint8) if kw["monitor_index"] == 1 else np.zeros((1080, 1920, 4), np.uint8))
    be = WgcMonitorBackend(lambda: two, wc=wc, first_frame_timeout=1.0)
    f = wait_frame(be, (100, 100, 300, 80))
    assert f.shape == (80, 300, 3)
    used = [i.kw["monitor_index"] for i in FakeWindowsCapture.instances if not i.stopped]
    assert used == [2]
    be.close()
    assert all(i.stopped for i in FakeWindowsCapture.instances)


# ---------------- DXGI -------------------------------------------------------------------------
def test_dxgi_caches_last_frame_and_recreates_on_access_lost():
    wc = make_module()
    img = np.zeros((1080, 1920, 4), np.uint8)
    img[100:150, 200:300, :3] = (7, 8, 9)
    be = DxgiBackend(lambda: MON, wc=wc)
    assert be.grab((200, 100, 100, 50)) is None                         # nothing acquired yet
    FakeDxgiSession.frames = [img, None]
    f = be.grab((200, 100, 100, 50))
    assert tuple(f[0, 0]) == (7, 8, 9) and f.shape == (50, 100, 3)
    assert tuple(be.grab((200, 100, 100, 50))[0, 0]) == (7, 8, 9)     # screen static -> cached frame, not None
    FakeDxgiSession.frames = [RuntimeError("Duplication access lost; the duplication must be recreated"), img]
    assert be.grab((200, 100, 100, 50)) is not None                    # recovered within the same call
    assert len(FakeDxgiSession.instances) == 2
    FakeDxgiSession.frames = [RuntimeError("something else")]
    with pytest.raises(CaptureError):
        be.grab((200, 100, 100, 50))


# ---------------- manager --------------------------------------------------------------------------
class Stub:
    name = "stub"

    def __init__(self, name, frames=None, black=None, fail=None):
        self.name, self.frames, self.black, self.fail, self.closed, self.calls = name, frames, black, fail, False, 0

    def grab(self, rect):
        self.calls += 1
        if self.fail:
            raise self.fail
        return np.full((rect[3], rect[2], 3), 90, np.uint8)

    def probe_black(self):
        return self.black

    def monitors(self): return MON
    def client_rect(self): return None
    def close(self): self.closed = True


def mgr(stubs, **kw):
    clk = Clock()
    m = CaptureManager(kw.pop("mode", "screen"), factories={k: (lambda v=v: v) for k, v in stubs.items()},
                       monitors=lambda: MON, clock=clk, **kw)
    return m, clk


def test_manager_skips_unavailable_backends_at_creation():
    def broken():
        raise CaptureError("not installed")
    m = CaptureManager("screen", factories={"wgc-monitor": broken, "dxgi": lambda: Stub("dxgi"), "mss": lambda: Stub("mss")},
                       monitors=lambda: MON)
    assert m.grab((0, 0, 20, 20)).shape == (20, 20, 3) and m.active == "dxgi" and any("not installed" in n for n in m.notes)


def test_manager_switches_after_repeated_errors_and_after_black_probes():
    a, b = Stub("wgc-monitor", fail=RuntimeError("boom")), Stub("dxgi")
    m, clk = mgr({"wgc-monitor": a, "dxgi": b, "mss": Stub("mss")})
    for _ in range(2):
        with pytest.raises(CaptureError):
            m.grab((0, 0, 20, 20))
    assert a.closed and m.active == "dxgi" and m.grab((0, 0, 20, 20)) is not None
    blk = Stub("wgc-monitor", black=True)
    m2, clk2 = mgr({"wgc-monitor": blk, "dxgi": Stub("dxgi"), "mss": Stub("mss")}, black_limit=3, probe_every=1.0)
    for _ in range(4):
        m2.grab((0, 0, 20, 20))
        clk2.t += 1.1
    assert m2.active == "dxgi" and blk.closed


def test_manager_window_mode_uses_window_chain_and_reports_missing_window():
    api = Api()
    win = Stub("wgc-window")
    m, clk = mgr({"wgc-window": win, "dxgi": Stub("dxgi"), "wgc-monitor": Stub("m"), "mss": Stub("mss")},
                 mode="auto", window_title="Game", winapi=api)
    assert m._chain[0] == "wgc-window" and m.grab((0, 0, 20, 20)) is not None
    api2 = Api()
    api2.found = None
    m3 = CaptureManager("window", "Game", winapi=api2, wc=make_module(), monitors=lambda: MON)
    with pytest.raises(WindowGone):
        m3.grab((0, 0, 20, 20))
    m4 = CaptureManager("auto", "", winapi=api, wc=make_module(), monitors=lambda: MON,
                        factories={"wgc-monitor": lambda: Stub("wgc-monitor")})
    assert m4._chain[0] == "wgc-monitor"                               # no window configured => screen mode


def test_manager_client_rect_follows_window():
    api = Api()
    m = CaptureManager("auto", "Game", winapi=api, wc=make_module(), monitors=lambda: MON,
                       factories={"wgc-window": lambda: Stub("wgc-window")})
    assert m.client_rect() == api.client
    api.minimized = True
    assert m.client_rect() is None
    api.minimized, api.alive = False, False
    m._hwnd = None
    assert m.client_rect() is None


def test_monitor_source_refreshes_after_ttl():
    clk, calls = Clock(), []
    src = MonitorSource(ttl=2.0, clock=clk, enumerate_fn=lambda: (calls.append(1), [Monitor(0, 0, 0, 1920 if len(calls) == 1 else 1280, 720)])[1])
    assert src()[0].width == 1920 and src()[0].width == 1920 and len(calls) == 1
    clk.t = 3
    assert src()[0].width == 1280                                       # display mode changed (game went fullscreen)


# ---------------- window-relative regions ------------------------------------------------------------
def test_window_space_regions_follow_the_window():
    client = (101, 81, 998, 608)
    r = region_from_client((201, 581, 500, 100), client, "sub")
    assert r.space == "window" and resolve(r, MON, client) == (201, 581, 500, 100)
    moved_resized = (300, 200, 1996, 1216)                              # window moved and doubled in size
    assert resolve(r, MON, moved_resized) == (300 + round(r.x * 1996), 200 + round(r.y * 1216),
                                              round(r.w * 1996), round(r.h * 1216))
    assert resolve(r, MON, None) is None                                # window gone/minimized
    assert resolve(Region(x=.1, y=.1, w=.2, h=.2), MON) == (192, 108, 384, 216)   # monitor space unchanged


def test_manager_configure_rebuilds_only_when_something_changed():
    a = Stub("wgc-monitor")
    m = CaptureManager("screen", factories={"wgc-monitor": lambda: a, "dxgi": lambda: Stub("dxgi"), "mss": lambda: Stub("mss"),
                                            "wgc-window": lambda: Stub("wgc-window")}, monitors=lambda: MON, winapi=Api())
    m.grab((0, 0, 20, 20))
    m.configure("screen", "", "")                                  # unchanged: the running capture must not restart
    assert not a.closed
    m.configure("auto", "My Game", "")                             # now a window target: chain changes, old backend closed
    assert a.closed and m._chain[0] == "wgc-window"
