"""TranslationService: TM-first, sentence-level, deduplicated, failure-tolerant.

Flow for one OCR block:
  clean -> split speaker -> split sentences -> (TM lookup per sentence)
  -> missing sentences go to the engine in ONE batch -> validate -> store.

Guarantees
* a sentence already in any readable bank never reaches the network;
* identical sentences inside one block, or requested concurrently by two
  threads, cost one engine call (lookup is re-checked under the engine lock);
* only validated results are stored; failures never poison the memory;
* repeated network failures open a short circuit-breaker so the pipeline
  keeps running offline from the TM instead of hanging on timeouts;
* ``is_current()`` lets the caller (region revision) cancel stale work
  before any network call is made.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from ..engines.base import EngineContext, TranslationEngine
from ..engines.errors import AuthError, Cancelled, EngineError, NetworkError
from .normalize import clean_display, has_letters, split_sentences
from .speaker import SpeakerSplit, split_speaker, split_speaker_multiline
from .speaker_rule import normalize_separator_layout
from .tm import TranslationMemory

ORIGIN_TM, ORIGIN_ENGINE, ORIGIN_UNAVAILABLE, ORIGIN_SKIPPED = "tm", "engine", "unavailable", "skipped"


@dataclass
class SentenceResult:
    source: str
    translation: str | None
    origin: str


@dataclass
class BlockResult:
    speaker: str | None
    sentences: list[SentenceResult] = field(default_factory=list)
    error: str | None = None

    @property
    def translation(self) -> str:
        return " ".join(s.translation for s in self.sentences if s.translation)

    @property
    def complete(self) -> bool:
        return all(s.translation or s.origin == ORIGIN_SKIPPED for s in self.sentences)

    @property
    def engine_calls_needed(self) -> bool:
        return any(s.origin == ORIGIN_UNAVAILABLE for s in self.sentences)


class TranslationService:
    def __init__(
        self,
        engine: Callable[[], TranslationEngine | None],
        write_tm: TranslationMemory,
        read_tms: list[TranslationMemory] | None = None,
        *,
        src_lang: str = "en",
        tgt_lang: str = "fa",
        offline_only: bool = False,
        min_letters: int = 2,
        breaker_threshold: int = 3,
        breaker_cooldown: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._engine_getter = engine
        self.write_tm = write_tm
        self.read_tms = [write_tm] + [t for t in (read_tms or []) if t is not write_tm]
        self.src_lang, self.tgt_lang = src_lang, tgt_lang
        self.offline_only, self.min_letters = offline_only, min_letters
        self._lock = threading.Lock()                 # serialises engine calls (== in-flight dedupe)
        self._fail_streak, self._open_until = 0, 0.0
        self._threshold, self._cooldown, self._clock = breaker_threshold, breaker_cooldown, clock
        self.stats = {"tm_hits": 0, "engine_sentences": 0, "engine_calls": 0, "errors": 0, "last_engine_ms": 0.0}
        self.last_error: str | None = None

    # ---- public --------------------------------------------------------------
    def translate_block(
        self, text: str, *, known_speakers: list[str] | None = None, style_prompt: str = "",
        game: str = "", glossary: dict[str, str] | None = None, context_lines: list[str] | None = None,
        is_current: Callable[[], bool] = lambda: True, detect_separator: bool = True,
    ) -> BlockResult:
        if detect_separator:                                       # "NAME / ----- / text" -> "NAME: text": same parser, colour and style as the colon form
            text = normalize_separator_layout(text)
        split: SpeakerSplit | None = split_speaker_multiline(text, known_speakers) if detect_separator else None
        if split is None:
            split = split_speaker(clean_display(text), known_speakers)
        sentences = split_sentences(split.body)
        result = BlockResult(speaker=split.name)
        for s in sentences:
            if not has_letters(s, self.min_letters):
                result.sentences.append(SentenceResult(s, s, ORIGIN_SKIPPED))   # "...", "!!", digits
                continue
            hit = self._lookup(s)
            if hit is not None:
                result.sentences.append(SentenceResult(s, hit, ORIGIN_TM))
            else:
                result.sentences.append(SentenceResult(s, None, ORIGIN_UNAVAILABLE))
        pending = [r for r in result.sentences if r.origin == ORIGIN_UNAVAILABLE]
        if pending and not self.offline_only:
            self._translate_pending(pending, result, style_prompt, game, glossary or {},
                                    context_lines or [], is_current)
        return result

    def set_memories(self, write_tm: TranslationMemory, read_tms: list[TranslationMemory] | None = None) -> None:
        """Switch banks at runtime (user picks another game). Serialised with in-flight translations."""
        with self._lock:
            self.write_tm = write_tm
            self.read_tms = [write_tm] + [t for t in (read_tms or []) if t is not write_tm]

    def breaker_open(self) -> bool:
        return self._clock() < self._open_until

    # ---- internals -------------------------------------------------------------
    def _lookup(self, sentence: str) -> str | None:
        for tm in self.read_tms:
            e = tm.get(sentence, self.src_lang, self.tgt_lang)
            if e:
                self.stats["tm_hits"] += 1
                return e.translation
        return None

    def _translate_pending(self, pending, result, style, game, glossary, context, is_current):
        # unique sentences only, preserving order (keyed by exact text; TM handles normalisation)
        unique: dict[str, list[SentenceResult]] = {}
        for r in pending:
            unique.setdefault(r.source, []).append(r)
        with self._lock:
            if not is_current():                       # stale region: do not spend tokens
                result.error = "cancelled"
                return
            if self.breaker_open():
                result.error = self.last_error or "اتصال موقتاً قطع است."
                return
            engine = self._engine_getter()
            if engine is None:
                result.error = "هیچ موتور ترجمه‌ای انتخاب نشده است."
                return
            # re-check after acquiring the lock: another thread may have just stored these
            for src in list(unique):
                hit = self._lookup(src)
                if hit is not None:
                    for r in unique.pop(src):
                        r.translation, r.origin = hit, ORIGIN_TM
            if not unique:
                return
            ctx = EngineContext(self.src_lang, self.tgt_lang, style if engine.uses_prompt else "",
                                game, glossary, context, is_current)
            texts = list(unique)
            for i in range(0, len(texts), max(1, engine.max_batch)):
                chunk = texts[i:i + max(1, engine.max_batch)]
                if not self._run_chunk(engine, chunk, ctx, unique, result):
                    break

    def _run_chunk(self, engine, chunk, ctx, unique, result) -> bool:
        t0 = time.perf_counter()
        try:
            self.stats["engine_calls"] += 1
            outs = engine.translate_batch(chunk, ctx)
            self.stats["last_engine_ms"] = (time.perf_counter() - t0) * 1000
            if len(outs) != len(chunk):
                raise EngineError("تعداد ترجمه‌ها با ورودی برابر نبود.")
        except Cancelled:                                  # the text is gone: not an error, nothing to count or show
            result.error = "cancelled"
            return False
        except AuthError as exc:
            return self._fail(result, exc, trip=False)
        except NetworkError as exc:
            return self._fail(result, exc, trip=True)
        except EngineError as exc:
            return self._fail(result, exc, trip=False)
        self._fail_streak = 0
        missing = []
        for src, tr in zip(chunk, outs):
            if self._valid(src, tr):
                self._accept(engine, src, tr, unique[src])
            else:
                missing.append(src)
        if missing and len(chunk) > 1:                 # retry bad ones one by one, once
            for src in missing:
                try:
                    self.stats["engine_calls"] += 1
                    tr = engine.translate_batch([src], ctx)[0]
                except EngineError as exc:
                    return self._fail(result, exc, trip=isinstance(exc, NetworkError))
                if self._valid(src, tr):
                    self._accept(engine, src, tr, unique[src])
        return True

    def _accept(self, engine, src, tr, rows):
        tr = clean_display(tr, keep_zwnj=True)
        self.write_tm.put(src, tr, self.src_lang, self.tgt_lang, engine=engine.id, model=engine.model_name)
        self.stats["engine_sentences"] += 1
        for r in rows:
            r.translation, r.origin = tr, ORIGIN_ENGINE

    @staticmethod
    def _valid(src: str, tr: str | None) -> bool:
        return bool(tr and tr.strip() and len(tr) <= max(400, len(src) * 8))

    def _fail(self, result: BlockResult, exc: EngineError, *, trip: bool) -> bool:
        self.stats["errors"] += 1
        self.last_error = result.error = str(exc)
        if trip:
            self._fail_streak += 1
            if self._fail_streak >= self._threshold:
                wait = exc.retry_after or self._cooldown
                self._open_until = self._clock() + wait
        elif getattr(exc, "retry_after", None):
            self._open_until = self._clock() + exc.retry_after
        return False
