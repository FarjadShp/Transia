import numpy as np
import pytest

from transia.core.config import Settings
from transia.core.regions import Monitor, Region, RegionStore, region_from_pixels, resolve
from transia.core.runner import LiveRunner, RunnerEvents
from transia.core.service import TranslationService
from transia.core.tm import TranslationMemory
from transia.engines.base import TranslationEngine
from transia.ocr.base import OcrLine, OcrResult, order_lines

MON = [Monitor(0, 0, 0, 1920, 1080), Monitor(1, 1920, 0, 2560, 1440)]


# ---------------- regions ------------------------------------------------------------
def test_region_roundtrip_and_resolution_independence():
    r = region_from_pixels((384, 810, 1152, 150), MON, "sub")
    assert r.monitor == 0 and resolve(r, MON) == (384, 810, 1152, 150)
    scaled = [Monitor(0, 0, 0, 3840, 2160), MON[1]]                 # same region on a 4K monitor
    assert resolve(r, scaled) == (768, 1620, 2304, 300)


def test_region_on_second_monitor_and_clamping():
    r = region_from_pixels((2000, 100, 400, 100), MON)
    assert r.monitor == 1 and resolve(r, MON) == (2000, 100, 400, 100)
    r2 = region_from_pixels((1700, 900, 300, 300), MON)              # spills over the edge: clamped to monitor 0
    assert r2.monitor == 0 and resolve(r2, MON)[0] + resolve(r2, MON)[2] <= 1920
    assert resolve(Region(monitor=5, x=.1, y=.1, w=.2, h=.2), MON) is None   # monitor unplugged
    assert not Region(x=.5, y=.5, w=.6, h=.1).valid()


def test_region_store_persists_and_tolerates_junk(tmp_path):
    s = Settings(tmp_path / "s.json")
    st = RegionStore(s)
    a = st.add(region_from_pixels((0, 0, 400, 100), MON, "A"))
    b = st.add(region_from_pixels((0, 200, 400, 100), MON, "B"))
    st.set_enabled(a.id, False)
    assert [r.name for r in RegionStore(Settings(tmp_path / "s.json")).enabled()] == ["B"]
    s.set("regions", s.get("regions") + [{"bogus": 1}])
    assert len(RegionStore(s).all()) == 2
    st.remove(b.id)
    assert [r.name for r in st.all()] == ["A"]


# ---------------- ocr ordering ---------------------------------------------------------
def test_order_lines_merges_words_and_keeps_distant_segments_apart():
    ws = [OcrLine("going?", (200, 10, 80, 30), .9), OcrLine("Where", (10, 12, 90, 30), .95),
          OcrLine("are", (110, 14, 50, 26), .9), OcrLine("Second line", (10, 60, 200, 30), .9),
          OcrLine("HUD", (900, 12, 60, 30), .9)]
    got = [l.text for l in order_lines(ws)]
    assert got[0] == "Where are going?" and "HUD" in got and "Second line" in got
    assert order_lines([]) == []


def test_overlapping_boxes_do_not_duplicate_words():
    """Real detector output seen on a rendered subtitle: 'Where a' | 'are you ' with overlapping boxes."""
    ws = [OcrLine("JASoN: Where a", (12, 16, 306, 37), .97), OcrLine("are you ", (299, 24, 163, 32), .97),
          OcrLine("going?", (454, 18, 136, 40), 1.0)]
    assert [l.text for l in order_lines(ws)] == ["JASoN: Where are you going?"]
    far = [OcrLine("It is a", (0, 0, 100, 30), .9), OcrLine("apple", (110, 0, 80, 30), .9)]       # NOT overlapping: untouched
    assert [l.text for l in order_lines(far)] == ["It is a apple"]


# ---------------- runner with fakes ------------------------------------------------------
class SyncExecutor:
    def submit(self, fn, *a, **k):
        fn(*a, **k)


class FakeCapture:
    def __init__(self):
        self.frame, self.calls, self.fail = None, 0, False

    def grab(self, rect):
        self.calls += 1
        if self.fail:
            raise RuntimeError("capture exploded")
        return self.frame

    def client_rect(self):                    # same surface as CaptureBackend
        return None

    def configure(self, mode, title, exe):
        self.configured = (mode, title, exe)

    def close(self):
        pass


class FakeOcr:
    def __init__(self):
        self.text, self.calls, self.fail = "", 0, False

    def read(self, frame):
        self.calls += 1
        if self.fail:
            raise RuntimeError("ocr exploded")
        return OcrResult([OcrLine(self.text, (0, 0, 10, 10), .9)] if self.text else [])


class Stub(TranslationEngine):
    id, max_batch = "stub", 5

    def __init__(self):
        super().__init__()
        self.calls = []

    def translate_batch(self, texts, ctx):
        self.calls.append(list(texts))
        return [f"فا:{t}" for t in texts]


def noise(seed, text=False):
    """Background noise + (optionally) a bright 'text bar' whose position depends on the seed,
    so different seeds are genuinely different pictures, like different dialogue lines."""
    f = (np.random.default_rng(seed).random((100, 400, 3)) * 40 + 60).astype(np.uint8)
    if text:
        x = 10 + (seed * 53) % 150
        f[40:60, x:x + 180] = 255
    return f


class Rig:
    def __init__(self, hold=0.7, regions=None):
        self.t = 0.0
        self.cap, self.ocr, self.engine = FakeCapture(), FakeOcr(), Stub()
        self.tm = TranslationMemory()
        self.service = TranslationService(lambda: self.engine, self.tm)
        self.regions = regions if regions is not None else [region_from_pixels((100, 100, 400, 100), MON, "r")]
        self.shown, self.cleared, self.status = [], [], []
        ev = RunnerEvents(on_translation=lambda rid, res, rect, src: self.shown.append((rid, res.translation, src)),
                          on_clear=self.cleared.append, on_status=self.status.append)
        self.runner = LiveRunner(capture=self.cap, ocr=self.ocr, service=self.service, regions=lambda: self.regions,
                                 monitors=lambda: MON, events=ev, poll_s=0.5, min_gap_s=0.0, hold_s=hold,
                                 executor=SyncExecutor(), clock=lambda: self.t)

    def step(self, n=1, dt=0.5):
        for _ in range(n):
            self.runner.tick()
            self.t += dt


def test_full_cycle_appear_unchanged_change_vanish():
    g = Rig()
    g.cap.frame, g.ocr.text = noise(1, True), "Where are you going?"
    g.step(2)                                                       # wait -> ocr -> translate
    assert g.shown == [(g.regions[0].id, "فا:Where are you going?", "Where are you going?")]
    ocr_calls, eng_calls = g.ocr.calls, len(g.engine.calls)
    g.step(6)                                                       # static picture: zero OCR, zero API
    assert (g.ocr.calls, len(g.engine.calls)) == (ocr_calls, eng_calls) and not g.cleared
    g.cap.frame, g.ocr.text = noise(2, True), "Stay here."          # new dialogue
    g.step(2)
    assert g.shown[-1][1] == "فا:Stay here."
    g.cap.frame, g.ocr.text = noise(3), ""                          # text disappears
    g.step(2)
    assert not g.cleared                                            # hold time not over yet
    g.step(3)
    assert g.cleared == [g.regions[0].id]                           # removed, even though picture is static


def test_ocr_flicker_does_not_retranslate_and_returning_text_cancels_hold():
    g = Rig(hold=2.0)
    g.cap.frame, g.ocr.text = noise(1, True), "Where are you going?"
    g.step(2)
    n = len(g.engine.calls)
    g.cap.frame, g.ocr.text = noise(2, True), "WHERE are you goinq?"   # same text, OCR noise
    g.step(3)
    assert len(g.engine.calls) == n and len(g.shown) == 1
    g.cap.frame, g.ocr.text = noise(3), ""                           # brief dropout...
    g.step(2)
    g.cap.frame, g.ocr.text = noise(4, True), "Where are you going?"   # ...text is back within hold time
    g.step(4)
    assert g.cleared == [] and len(g.shown) == 1                    # same text again: still shown, no re-translation
    assert g.runner._states[g.regions[0].id].gone_since is None      # hold timer was cancelled


def test_stale_translation_is_dropped_when_text_changes_mid_flight():
    g = Rig()
    results = []

    class Deferred:
        def submit(self, fn, *a, **k):
            results.append((fn, a, k))
    g.runner._executor = Deferred()
    g.cap.frame, g.ocr.text = noise(1, True), "First line here."
    g.step(2)                                                       # job 1 queued, not run
    g.cap.frame, g.ocr.text = noise(2, True), "Completely different text."
    g.step(2)                                                       # job 2 queued
    for fn, a, k in results:                                         # run late, in order
        fn(*a, **k)
    assert [s[1] for s in g.shown] == ["فا:Completely different text."]     # job 1 dropped, never shown
    assert g.engine.calls == [["Completely different text."]]               # and never even sent (is_current)


def test_region_move_resets_and_hides():
    g = Rig()
    g.cap.frame, g.ocr.text = noise(1, True), "Hello there friend."
    g.step(2)
    g.regions[0].x += 0.1
    g.step(1)
    assert g.cleared == [g.regions[0].id]


def test_disabling_region_clears_and_pause_resume():
    g = Rig()
    g.cap.frame, g.ocr.text = noise(1, True), "Hello there friend."
    g.step(2)
    g.regions = []
    g.step(1)
    assert g.cleared and g.runner._states == {}
    g.regions = [region_from_pixels((100, 100, 400, 100), MON, "r")]
    g.runner.pause()
    assert g.runner.paused and g.status[-1] == "paused"
    g.runner.resume()
    assert not g.runner.paused


def test_failures_do_not_kill_the_loop_and_are_reported():
    g = Rig()
    g.cap.frame, g.ocr.text = noise(1, True), "Hello there friend."
    g.cap.fail = True
    g.step(2)
    assert g.runner.errors and "capture exploded" in g.runner.errors[-1]
    g.cap.fail, g.ocr.fail = False, True
    g.step(3)
    assert "ocr exploded" in g.runner.errors[-1]
    g.ocr.fail = False
    g.step(3)
    assert g.shown                                                   # recovered by itself


def test_two_regions_are_independent():
    r1 = region_from_pixels((100, 100, 400, 100), MON, "a")
    r2 = region_from_pixels((100, 400, 400, 100), MON, "b")
    g = Rig(regions=[r1, r2])
    g.cap.frame, g.ocr.text = noise(1, True), "Same text in both."
    g.step(2)
    assert {s[0] for s in g.shown} == {r1.id, r2.id} and len(g.engine.calls) == 1   # 2nd served from TM


def test_translate_once_is_not_persistent_and_ignores_blank():
    g = Rig(regions=[])
    g.cap.frame, g.ocr.text = noise(1, True), "Press start to continue."
    res = g.runner.translate_once((0, 0, 400, 100))
    assert res.translation == "فا:Press start to continue." and g.shown[-1][0] == "once"
    assert g.runner._states == {}
    g.ocr.text = "..."
    assert g.runner.translate_once((0, 0, 400, 100)) is None


def test_offline_engine_failure_keeps_showing_nothing_but_reports(tmp_path):
    from transia.engines.errors import NetworkError
    g = Rig()
    g.engine.translate_batch = lambda t, c: (_ for _ in ()).throw(NetworkError("no internet"))
    g.cap.frame, g.ocr.text = noise(1, True), "Hello there friend."
    g.step(2)
    assert g.shown == [] and any("no internet" in s for s in g.status)
