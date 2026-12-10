"""SpeechStudio: turns final translations into sound, independently of the translation system.

Control flow lives on the GUI thread (no locks needed); synthesis runs on ONE worker thread; playback is done by Qt.
Nothing is created (no thread, no player, no folder) until the studio is enabled AND something has to be spoken.
"""
from __future__ import annotations

import itertools
import logging
import queue
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .base import Cancelled, EngineError, SynthRequest, TtsContext, clean_speech_text
from .cache import AudioCache, cache_key
from .config import TtsConfig
from .engines import build_engines
from .modelcatalog import ModelCatalog
from .request import prepare_inputs

log = logging.getLogger("transia.tts")
SAMPLE_TEXT = "سلام! این یک نمونه‌ی آزمایشی برای شنیدن صدای ترجمه است."
MAX_WAITING = 5
_ids = itertools.count(1)


@dataclass
class Job:
    text: str
    engine: str
    voice: str
    lang: str
    rate: int
    style: str
    volume: int
    manual: bool
    id: int = field(default_factory=lambda: next(_ids))
    cancelled: threading.Event = field(default_factory=threading.Event)
    cached: bool = False


class SpeechStudio(QObject):
    state_changed = Signal(str)               # "idle" | "synthesizing" | "playing"
    error = Signal(str)                       # message for the user
    voices_ready = Signal(str, object, str)   # engine id, VoiceList | None, error text
    last_changed = Signal(str)                # last translation text (for "read again")
    policy_changed = Signal()                 # enabled / read_only changed (subtitle policy)
    _submit_sig = Signal(object)
    _ready_sig = Signal(object, object, str)

    def __init__(self, data_dir, settings, secrets, profiles, *, player=None, engines=None, parent=None):
        super().__init__(parent)
        self.dir = Path(data_dir) / "tts"
        self.settings, self.profiles = settings, profiles
        self.config = TtsConfig(profiles, settings)
        self.ctx = TtsContext(secrets, settings.get, self.dir / "models")
        self.engines = engines if engines is not None else build_engines(self.ctx)
        self.catalog = ModelCatalog(self.dir / "model_lists.json")
        self.cache = AudioCache(self.dir, int(self.config.g("cache_mb")))
        self._player = player
        self._player_connected = False
        self._q: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None
        self._pending: list[Job] = []
        self._ready: deque = deque()
        self._current: tuple[Job, Path] | None = None
        self._epoch = 0
        self._state = "idle"
        self.last_text = ""
        self._recent: tuple[str, float] = ("", 0.0)
        self.voice_cache: dict[str, object] = {}
        self._pause = QTimer(self)
        self._pause.setSingleShot(True)
        self._pause.timeout.connect(self._pump)
        self._submit_sig.connect(self._on_submit)
        self._ready_sig.connect(self._on_ready)

    # ---- configuration helpers --------------------------------------------------------------------------------------------
    def cfg(self) -> dict:
        return self.config.get()

    def enabled(self) -> bool:
        return bool(self.cfg()["enabled"])

    def subtitles_suppressed(self) -> bool:
        """True only while the studio is on AND the user chose 'read only, no subtitle'. Otherwise subtitles behave as always."""
        c = self.cfg()
        return bool(c["enabled"] and c["read_only"])

    def set_option(self, key: str, value) -> None:
        self.config.set(key, value)
        if key in ("enabled", "read_only"):
            self.policy_changed.emit()
        if (key == "enabled" or key == "auto_read") and not value:
            self.stop()
        if key == "enabled" and not value or key == "engine":
            self._release_engines(keep=str(value) if key == "engine" else "")

    def _release_engines(self, keep: str = "") -> None:
        """Engines that hold a process (Piper) are released when the studio is switched off or another engine is chosen."""
        for eid, eng in self.engines.items():
            if eid != keep:
                try:
                    eng.shutdown()
                except Exception:
                    log.exception("engine shutdown")

    def on_profile_changed(self) -> None:
        self.stop()
        self.last_text = ""
        self._recent = ("", 0.0)
        self.policy_changed.emit()

    def lang(self) -> str:
        return str(self.settings.get("general.tgt_lang", "fa") or "fa")

    # ---- entry points ---------------------------------------------------------------------------------------------------------
    def on_translation(self, result) -> None:
        """Called (from ANY thread) with every final translation. Does nothing at all while the studio is off."""
        cfg = self.cfg()
        if not cfg["enabled"]:
            return
        text = clean_speech_text(getattr(result, "translation", "") or "")
        if not text:
            return
        if cfg["include_speaker"] and getattr(result, "speaker", None):
            text = f"{result.speaker}: {text}"
        self.last_text = text
        self.last_changed.emit(text)
        if not cfg["auto_read"] or self._is_duplicate(text, cfg):
            return
        self._recent = (_norm(text), time.monotonic())
        self._submit(text, cfg, manual=False)

    def speak_manual(self, text: str) -> bool:
        """Read ``text`` now (test button / read again / read selection). Works even if auto-read is off."""
        text = clean_speech_text(text)
        if not text:
            self.error.emit("متنی برای خواندن وجود ندارد.")
            return False
        return self._submit(text, self.cfg(), manual=True)

    def replay_last(self) -> bool:
        if not self.last_text:
            self.error.emit("هنوز ترجمه‌ای برای خواندن مجدد دریافت نشده است.")
            return False
        return self.speak_manual(self.last_text)

    def stop(self) -> None:
        self._cancel_all()
        self._set_state("idle")

    # ---- submit -----------------------------------------------------------------------------------------------------------------
    def _is_duplicate(self, text: str, cfg: dict) -> bool:
        if not cfg["skip_duplicates"]:
            return False
        last, at = self._recent
        return _norm(text) == last and time.monotonic() - at < cfg["dedupe_s"]

    def _submit(self, text: str, cfg: dict, *, manual: bool) -> bool:
        eid = cfg["engine"]
        eng = self.engines.get(eid)
        if eng is None:
            self.error.emit("هیچ موتور صوتی انتخاب نشده است.")
            return False
        st = eng.status()
        if not st.ready:
            self.error.emit(f"{eng.label}: {st.message}")
            return False
        ec = {**{"voice": "", "rate": 0, "style": ""}, **cfg["engines"].get(eid, {})}
        spoken, style = prepare_inputs(text, ec["style"], eng)          # transcript and delivery instruction are separated HERE, once
        job = Job(spoken, eid, ec["voice"], self.lang(), int(ec["rate"]) if eng.supports_rate else 0, style, cfg["volume"], manual)
        self._submit_sig.emit(job)
        return True

    def _on_submit(self, job: Job) -> None:
        mode = self.cfg()["queue_mode"]
        if job.manual or mode == "replace":
            self._cancel_all()
        elif mode == "skip_busy" and (self._pending or self._current):
            return
        elif mode == "queue" and len(self._pending) >= MAX_WAITING:
            old = self._pending.pop(0)                    # drop the oldest waiting line, keep the newest
            old.cancelled.set()
            self._ready = deque(x for x in self._ready if x[0] is not old)
        self._pending.append(job)
        self._set_state("synthesizing" if self._current is None else self._state)
        self._ensure_worker()
        self._q.put(job)

    # ---- worker ----------------------------------------------------------------------------------------------------------------------
    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._work, name="transia-tts", daemon=True)
            self._worker.start()

    def _work(self) -> None:
        while True:
            job = self._q.get()
            if job is None:
                return
            if job.cancelled.is_set():
                continue
            path, err = None, ""
            try:
                path = self._produce(job)
            except Cancelled:
                continue
            except EngineError as exc:
                err = str(exc)
            except Exception as exc:                       # an engine bug must never kill the worker
                log.exception("tts engine failure")
                err = f"خطای غیرمنتظره در موتور صوتی ({type(exc).__name__})."
            self._ready_sig.emit(job, path, err)

    def _produce(self, job: Job) -> Path:
        eng = self.engines[job.engine]
        use_cache = bool(self.config.g("cache_enabled"))
        key = cache_key(job.engine, eng.cache_token(), job.voice, job.lang, str(job.rate), job.style, job.text)
        if use_cache:
            self.cache.max_bytes = max(1, int(self.config.g("cache_mb"))) * 1024 * 1024
            hit = self.cache.get(key)
            if hit:
                job.cached = True
                return hit
        audio = eng.synth(SynthRequest(job.text, job.voice, job.lang, job.rate, job.style, job.cancelled.is_set))
        if job.cancelled.is_set():
            raise Cancelled("cancelled")
        if use_cache:
            job.cached = True
            return self.cache.put(key, audio)
        return self.cache.temp_file(audio)

    # ---- GUI-thread state machine ------------------------------------------------------------------------------------------------------
    def _on_ready(self, job: Job, path, err: str) -> None:
        if job.cancelled.is_set():
            if path and not job.cached:
                self.cache.discard_temp(path)
            return
        if err or path is None:
            if job in self._pending:
                self._pending.remove(job)
            self.error.emit(err or "تولید صدا ناموفق بود.")
            self._after_item()
            return
        self._ready.append((job, path))
        self._pump()

    def _ensure_player(self):
        if self._player is None:
            from .player import QtAudioPlayer
            self._player = QtAudioPlayer(self)
        if not self._player_connected:
            self._player.finished.connect(self._on_finished)
            self._player.failed.connect(self._on_failed)
            self._player_connected = True
        return self._player

    def _pump(self) -> None:
        if self._current is not None or self._pause.isActive():
            return
        if not self._ready:
            self._set_state("synthesizing" if self._pending else "idle")
            return
        job, path = self._ready.popleft()
        self._current = (job, path)
        self._set_state("playing")
        self._ensure_player().play(path, job.volume / 100.0)

    def _finish_current(self) -> None:
        cur, self._current = self._current, None
        if cur:
            job, path = cur
            if not job.cached:
                self.cache.discard_temp(path)
            if job in self._pending:
                self._pending.remove(job)

    def _on_finished(self) -> None:
        if self._current is None:
            return
        self._finish_current()
        self._after_item()

    def _on_failed(self, msg: str) -> None:
        if self._current is None:
            return
        self._finish_current()
        self.error.emit(msg)
        self._after_item()

    def _after_item(self) -> None:
        if self._ready:
            gap = int(self.cfg()["pause_ms"])
            if gap > 0:
                self._pause.start(gap)
            else:
                self._pump()
        else:
            self._set_state("synthesizing" if self._pending else "idle")

    def _cancel_all(self) -> None:
        self._epoch += 1
        for j in self._pending:
            j.cancelled.set()
        self._pending.clear()
        for job, path in self._ready:
            if not job.cached:
                self.cache.discard_temp(path)
        self._ready.clear()
        self._pause.stop()
        self._finish_current()
        if self._player is not None:
            self._player.stop()

    def _set_state(self, st: str) -> None:
        if st != self._state:
            self._state = st
            self.state_changed.emit(st)

    @property
    def state(self) -> str:
        return self._state

    # ---- voices (network on a worker thread) ----------------------------------------------------------------------------------------------
    def refresh_voices(self, eid: str) -> None:
        eng = self.engines.get(eid)
        if eng is None:
            return

        def work():
            try:
                vl = eng.voices(self.lang())
                self.voice_cache[eid] = vl
                self.voices_ready.emit(eid, vl, "")
            except EngineError as exc:
                self.voices_ready.emit(eid, None, str(exc))
            except Exception as exc:
                log.exception("voice list failure")
                self.voices_ready.emit(eid, None, f"فهرست صداها دریافت نشد ({type(exc).__name__}).")
        threading.Thread(target=work, name="transia-tts-voices", daemon=True).start()

    def shutdown(self) -> None:
        try:
            self._cancel_all()
            self._release_engines()
            self._q.put(None)
            if self.dir.is_dir():
                self.cache.clean_tmp()
        except Exception:
            log.exception("speech studio shutdown")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()
