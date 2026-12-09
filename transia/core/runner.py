"""LiveRunner: the capture -> gate -> OCR -> translate -> overlay loop.

Design rules (each one prevents a known bug class):
* ``tick()`` does ONE synchronous pass over all regions -> deterministic tests;
  ``start()`` just calls it in a background thread.
* Network work never blocks capture: translation runs in an executor.
* Every region carries a ``revision``; any result whose revision is no longer
  current (text changed, region moved/disabled, paused) is DROPPED. This is
  what prevents old translations from lingering or landing on new text.
* A translation is removed after the source text has been gone for
  ``hold_ms`` (debounce against 1-frame OCR dropouts, no flicker).
* Nothing is OCR'd when the picture has not changed (RegionChangeGate).
* One failing region/frame/OCR call never kills the loop.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Executor, ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Callable

from .change_detect import RegionChangeGate, text_changed
from .normalize import has_letters
from .regions import Monitor, Region, resolve
from .service import BlockResult, TranslationService

log = logging.getLogger("transia.runner")


@dataclass
class RegionState:
    region: Region
    gate: RegionChangeGate = field(default_factory=RegionChangeGate)
    revision: int = 0
    last_rect: tuple | None = None
    last_text: str = ""
    shown: bool = False
    gone_since: float | None = None
    next_due: float = 0.0
    change_at: float | None = None      # first moment the picture started changing (for latency accounting)
    last_ocr_at: float = -1e9
    inflight: bool = False
    empty_reads: int = 0


@dataclass
class RunnerEvents:
    on_translation: Callable[[str, BlockResult, tuple, str], None] = lambda *a: None   # region_id, result, rect, source
    on_clear: Callable[[str], None] = lambda *a: None                                 # region_id
    on_status: Callable[[str], None] = lambda *a: None


class LiveRunner:
    def __init__(
        self, *, capture, ocr, service: TranslationService, regions: Callable[[], list[Region]],
        monitors: Callable[[], list[Monitor]], events: RunnerEvents | None = None,
        poll_s: float = 0.12, min_gap_s: float = 0.15, hold_s: float = 0.7, text_diff: int = 3, min_letters: int = 3,
        empty_reads_to_clear: int = 1, translate_kwargs: Callable[[], dict] | None = None,
        capture_guard: Callable[[tuple], object] | None = None, executor: Executor | None = None,
        client_rect: Callable[[], tuple | None] | None = None, text_filter: Callable[[str], str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.capture, self.ocr, self.service = capture, ocr, service
        self._regions, self._monitors = regions, monitors
        self._client = client_rect or (lambda: None)
        self._filter = text_filter or (lambda t: t)
        self.events = events or RunnerEvents()
        self.poll_s, self.min_gap_s, self.hold_s = poll_s, min_gap_s, hold_s
        self.text_diff, self.min_letters = text_diff, min_letters
        self.last_timing: dict = {}
        self.empty_reads_to_clear = empty_reads_to_clear
        self._tkw = translate_kwargs or (lambda: {})
        self._guard = capture_guard or (lambda rect: nullcontext())
        self._executor = executor or ThreadPoolExecutor(max_workers=2, thread_name_prefix="transia-tr")
        self._own_executor = executor is None
        self._clock = clock
        self._states: dict[str, RegionState] = {}
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop, self._paused = threading.Event(), threading.Event()
        self.errors: list[str] = []

    # ---- control ---------------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="transia-runner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        self.clear_all()
        if self._own_executor:
            self._executor.shutdown(wait=False, cancel_futures=True)

    def pause(self) -> None:
        self._paused.set()
        with self._lock:
            for st in self._states.values():
                st.revision += 1                          # in-flight results become stale
        self.events.on_status("paused")

    def resume(self) -> None:
        self._paused.clear()
        with self._lock:
            for st in self._states.values():
                st.gate.reset()
        self.events.on_status("running")

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def invalidate_region(self, region_id: str) -> None:
        """Region geometry/settings changed from the UI: drop its state so it is re-read from scratch."""
        with self._lock:
            st = self._states.pop(region_id, None)
            if st is not None:
                st.revision += 1
                if st.shown:
                    self.events.on_clear(region_id)

    def clear_all(self) -> None:
        with self._lock:
            for rid, st in list(self._states.items()):
                st.revision += 1
                if st.shown:
                    st.shown = False
                    self.events.on_clear(rid)
            self._states.clear()

    # ---- loop -------------------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.is_set():
            if self._paused.is_set():
                self._stop.wait(0.1)
                continue
            t0 = self._clock()
            try:
                self.tick()
            except Exception as exc:                      # pragma: no cover - last-resort guard
                self._note(f"tick: {exc!r}")
            self._stop.wait(max(0.01, min(0.04, self.poll_s / 2) - (self._clock() - t0)))

    def tick(self) -> None:
        now = self._clock()
        regions = {r.id: r for r in self._regions()}
        mons = self._monitors()
        client = self._client()                           # game window client area (None if not in window mode)
        with self._lock:
            for rid in [i for i in self._states if i not in regions]:          # removed / disabled region
                st = self._states.pop(rid)
                st.revision += 1
                if st.shown:
                    self.events.on_clear(rid)
            for rid, region in regions.items():
                st = self._states.setdefault(rid, RegionState(region))
                st.region = region
        for rid in list(regions):
            with self._lock:
                st = self._states.get(rid)
            if st is None:
                continue
            self._expire_gone(st, now)                     # must run even when the picture is static
            if now < st.next_due:
                continue
            try:
                self._process(st, resolve(st.region, mons, client), now)
            except Exception as exc:
                self._note(f"{st.region.name}: {exc!r}")
            st.next_due = now + self.poll_s

    def _process(self, st: RegionState, rect: tuple | None, now: float) -> None:
        if rect is None:                                   # monitor unplugged: treat as text gone
            self._source_gone(st, now, force=True)
            return
        if rect != st.last_rect:                           # moved / resized / resolution change
            with self._lock:
                st.revision += 1
                st.gate.reset()
                st.last_rect, st.last_text = rect, ""
            self._hide(st)
        with self._guard(rect):
            frame = self.capture.grab(rect)
        if frame is None:
            return
        decision = st.gate.decide(frame)
        if decision == "wait" and st.change_at is None:
            st.change_at = now                              # the picture just started to change
        elif decision == "skip":
            st.change_at = None
        if decision != "ocr" or now - st.last_ocr_at < self.min_gap_s:
            return
        t_ocr0 = self._clock()
        result = self.ocr.read(frame)
        t_ocr1 = self._clock()
        st.last_ocr_at = t_ocr1
        st.gate.mark_ocr_done(frame)
        text = self._filter(result.text).strip()          # ignore-words removed BEFORE any comparison/translation
        if not text or not has_letters(text, self.min_letters):
            st.empty_reads += 1
            if st.empty_reads >= self.empty_reads_to_clear:
                self._source_gone(st, now)
            return
        st.empty_reads, st.gone_since = 0, None
        if st.last_text and not text_changed(st.last_text, text, self.text_diff):
            return                                         # same text, OCR flicker only
        with self._lock:
            st.revision += 1
            rev, st.last_text, st.inflight = st.revision, text, True
        timing = {"change_at": st.change_at if st.change_at is not None else t_ocr0, "ocr_start": t_ocr0,
                  "ocr_ms": (t_ocr1 - t_ocr0) * 1000}
        st.change_at = None
        self._executor.submit(self._translate, st, text, rev, rect, timing)

    def _translate(self, st: RegionState, text: str, rev: int, rect: tuple, timing: dict | None = None) -> None:
        def current() -> bool:
            with self._lock:
                return st.revision == rev and not self._paused.is_set() and st.region.id in self._states
        t_tr0 = self._clock()
        try:
            res = self.service.translate_block(text, is_current=current, **self._tkw())
        except Exception as exc:
            self._note(f"translate: {exc!r}")
            return
        finally:
            st.inflight = False
        with self._lock:
            if st.revision != rev or self._paused.is_set():
                return                                     # stale: drop silently
            if res.translation:
                st.shown = True
        if res.translation:
            if timing:
                now = self._clock()
                from_bank = all(x.origin in ("tm", "skipped") for x in res.sentences)
                self.last_timing = {
                    "detect_ms": (timing["ocr_start"] - timing["change_at"]) * 1000, "ocr_ms": timing["ocr_ms"],
                    "translate_ms": (now - t_tr0) * 1000, "engine_ms": 0.0 if from_bank else self.service.stats.get("last_engine_ms", 0.0),
                    "total_ms": (now - timing["change_at"]) * 1000, "from_bank": from_bank}
            self.events.on_translation(st.region.id, res, rect, text)
        elif res.error and res.error != "cancelled":
            self.events.on_status(res.error)

    # ---- vanish handling ----------------------------------------------------------
    def _source_gone(self, st: RegionState, now: float, force: bool = False) -> None:
        """Text disappeared: remove the translation after ``hold_s`` (or at once if forced).

        The gate already guarantees the picture was stable when OCR found nothing, so one empty
        read is enough; the hold timer absorbs short flashes and is cancelled if text returns.
        """
        if not st.shown and not st.last_text:
            return
        if st.gone_since is None:
            st.gone_since = now
        if force:
            self._finish_gone(st)

    def _expire_gone(self, st: RegionState, now: float) -> None:
        if st.gone_since is not None and now - st.gone_since >= self.hold_s:
            self._finish_gone(st)

    def _finish_gone(self, st: RegionState) -> None:
        with self._lock:
            st.revision += 1                               # any in-flight translation is now stale
            st.last_text, st.gone_since, st.empty_reads = "", None, 0
        self._hide(st)

    def _hide(self, st: RegionState) -> None:
        if st.shown:
            st.shown = False
            self.events.on_clear(st.region.id)

    def _note(self, msg: str) -> None:
        log.warning(msg)
        self.errors = (self.errors + [msg])[-20:]
        self.events.on_status(msg)

    # ---- one-shot translation (hotkey) -----------------------------------------------
    def translate_once(self, rect: tuple, region_id: str = "once") -> BlockResult | None:
        """Capture ``rect`` once, OCR, translate. Does NOT create a persistent region."""
        with self._guard(rect):
            frame = self.capture.grab(rect)
        if frame is None:
            return None
        text = self._filter(self.ocr.read(frame).text).strip()
        if not text or not has_letters(text, self.min_letters):
            return None
        res = self.service.translate_block(text, **self._tkw())
        if res.translation:
            self.events.on_translation(region_id, res, rect, text)
        return res
