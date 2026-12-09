"""Keyless web translators: Google (public translation endpoint) and Yandex (public translation endpoint).

Design goals: few errors and low latency.
  * Google: ``translate-pa.googleapis.com/v1/translateHtml`` (primary, JSON-protobuf body ``[[[text...], src, tgt], "wt_lib"]``,
    answer ``[[translated...]]``) with the older ``translate_a/single`` endpoint as an automatic fallback.
  * Yandex: ``browser.translate.yandex.net/api/v1/tr.json/translate``.
  * ``RateGate``: max concurrent requests + minimum spacing, shared per host;
  * several sentences go in ONE request when the endpoint proves it keeps them aligned
    (otherwise automatic per-sentence fallback), so a dialogue costs one request, not five;
  * per-endpoint health: 429/5xx/network errors block that endpoint for a growing cool-down
    (honouring ``Retry-After``) and the next endpoint is used at once;
  * waiting/retrying stops immediately when the text is no longer on screen (``ctx.is_current``);
  * connections are kept alive and the system proxy is honoured (see ``http.py``).

These endpoints are NOT official public APIs: they can change or be blocked. Hence ``unofficial``.
"""
from __future__ import annotations

import html
import random
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

from .base import EngineContext, TranslationEngine, register
from .errors import AuthError, BadResponseError, Cancelled, EngineError, NetworkError, RateLimitError, ServerError

FAST_TIMEOUT = (4.0, 10.0)
CHROME_TRANSLATE_KEY = "AIzaSyATBXajvzQLTDHEQbcpq0Ihe0vWDHmO520"       # the public key of the page-translate endpoint
CHROME_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/133.0.0.0 Safari/537.36")
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="transia-web")


# --------------------------------------------------------------------------------------------------
class RateGate:
    """Limits concurrency and spaces request starts. Waiting aborts as soon as ``is_current()`` is False."""

    def __init__(self, max_concurrent: int = 2, min_interval: float = 0.06,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.max_concurrent, self.min_interval = max(1, int(max_concurrent)), max(0.0, float(min_interval))
        self._clock, self._sleep = clock, sleep
        self._cond = threading.Condition()
        self._active = 0
        self._next_start = 0.0

    @contextmanager
    def slot(self, is_current: Callable[[], bool] = lambda: True):
        with self._cond:
            while self._active >= self.max_concurrent:
                if not is_current():
                    raise Cancelled("cancelled")
                self._cond.wait(0.05)
            self._active += 1
            start_at = max(self._clock(), self._next_start)
            self._next_start = start_at + self.min_interval
        try:
            while True:                                     # wait for our start time, but give up if the text is gone
                wait = start_at - self._clock()
                if wait <= 0:
                    break
                if not is_current():
                    raise Cancelled("cancelled")
                self._sleep(min(wait, 0.05))
            yield
        finally:
            with self._cond:
                self._active -= 1
                self._cond.notify()


@dataclass
class EndpointState:
    blocked_until: float = 0.0
    streak: int = 0
    supports_batch: bool | None = None       # None = not known yet, True = verified, False = misaligned/unsupported
    ok: int = 0
    rate_limited: int = 0


@dataclass
class Endpoint:
    name: str
    label: str
    batch: bool                               # may several texts go in one request?
    call: Callable[[list[str], EngineContext], list[str | None]]


def _sleep_abortable(seconds: float, is_current, sleep=time.sleep, clock=time.monotonic) -> None:
    end = clock() + seconds
    while True:
        left = end - clock()
        if left <= 0:
            return
        if not is_current():
            raise Cancelled("cancelled")
        sleep(min(left, 0.05))


_GATES: dict[str, RateGate] = {}
_STATES: dict[str, EndpointState] = {}


def reset_shared_state() -> None:
    _GATES.clear()
    _STATES.clear()


class _WebChain(TranslationEngine):
    unofficial = True
    max_batch = 8
    uses_prompt = False
    HOST = ""
    COOLDOWN_BASE, COOLDOWN_MAX = 15.0, 120.0
    NET_COOLDOWN_BASE, NET_COOLDOWN_MAX = 5.0, 60.0

    def __init__(self, http=None, max_concurrent: int = 2, min_interval_ms: float = 60, *,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 rng: Callable[[], float] = random.random, gate: RateGate | None = None, states: dict | None = None):
        super().__init__(http)
        self._clock, self._sleep, self._rng = clock, sleep, rng
        key = f"{self.HOST}:{int(max_concurrent)}:{int(min_interval_ms)}"
        self.gate = gate or _GATES.setdefault(key, RateGate(max_concurrent, min_interval_ms / 1000.0, clock, sleep))
        self.states = states if states is not None else _STATES
        self.endpoints: list[Endpoint] = self._make_endpoints()
        for ep in self.endpoints:
            self.states.setdefault(f"{self.id}:{ep.name}", EndpointState())
        self.active = self.endpoints[0].name

    # -- to be provided by subclasses ------------------------------------------------------------
    def _make_endpoints(self) -> list[Endpoint]:
        raise NotImplementedError

    # -- health ------------------------------------------------------------------------------------
    def _st(self, ep: Endpoint) -> EndpointState:
        return self.states[f"{self.id}:{ep.name}"]

    def health(self) -> str:
        parts = []
        now = self._clock()
        for ep in self.endpoints:
            st = self._st(ep)
            flag = "▲" if ep.name == self.active else "·"
            if st.blocked_until > now:
                parts.append(f"{flag} {ep.label}: مسدود موقت ({st.blocked_until - now:.0f}s)")
            else:
                extra = f"، ۴۲۹: {st.rate_limited}" if st.rate_limited else ""
                parts.append(f"{flag} {ep.label}: سالم{extra}")
        return "  |  ".join(parts)

    def warm(self) -> None:
        self.http.warm(f"https://{self.HOST}/")

    # -- core ---------------------------------------------------------------------------------------
    def translate_batch(self, texts: list[str], ctx: EngineContext) -> list[str | None]:
        now = self._clock()
        order = [ep for ep in self.endpoints if self._st(ep).blocked_until <= now]
        if not order:
            wait = min(self._st(ep).blocked_until for ep in self.endpoints) - now
            raise RateLimitError("همه‌ی مسیرهای ترجمه موقتاً مسدودند؛ چند ثانیه بعد دوباره تلاش می‌شود.", retry_after=max(1.0, wait))
        last: EngineError | None = None
        for ep in order:
            if not ctx.is_current():
                raise Cancelled("cancelled")
            try:
                out = self._run_endpoint(ep, texts, ctx)
            except Cancelled:
                raise
            except AuthError:
                raise
            except RateLimitError as exc:
                self._fail(ep, exc, rate=True)
                last = exc
                continue
            except (NetworkError, ServerError, BadResponseError) as exc:
                self._fail(ep, exc, rate=False)
                last = exc
                continue
            st = self._st(ep)
            st.streak, st.blocked_until, st.ok = 0, 0.0, st.ok + 1
            self.active = ep.name
            return out
        assert last is not None
        if isinstance(last, RateLimitError):                # tell the service how long to stay away
            waits = [self._st(ep).blocked_until - self._clock() for ep in self.endpoints]
            last.retry_after = max(1.0, min(w for w in waits if w > 0) if any(w > 0 for w in waits) else 1.0)
        raise last

    def _fail(self, ep: Endpoint, exc: EngineError, rate: bool) -> None:
        st = self._st(ep)
        st.streak += 1
        if rate:
            st.rate_limited += 1
            base, cap = self.COOLDOWN_BASE, self.COOLDOWN_MAX
        else:
            base, cap = self.NET_COOLDOWN_BASE, self.NET_COOLDOWN_MAX
        cooldown = min(base * 2 ** (st.streak - 1), cap)
        if getattr(exc, "retry_after", None):
            cooldown = max(1.0, min(float(exc.retry_after), cap))
        st.blocked_until = self._clock() + cooldown

    def _backoff(self, attempt: int) -> float:
        return min(0.25 * 2 ** attempt, 2.0) * (0.8 + 0.4 * self._rng())

    def _call(self, ep: Endpoint, texts: list[str], ctx: EngineContext) -> list[str | None]:
        for attempt in (0, 1):                              # one quick retry for transient problems
            try:
                with self.gate.slot(ctx.is_current):
                    return ep.call(texts, ctx)
            except (NetworkError, ServerError, BadResponseError):
                if attempt == 1:
                    raise
            _sleep_abortable(self._backoff(attempt), ctx.is_current, self._sleep, self._clock)
        raise AssertionError("unreachable")                 # pragma: no cover

    @staticmethod
    def _aligned(out, n: int) -> bool:
        return isinstance(out, list) and len(out) == n and all(isinstance(x, str) and x.strip() for x in out)

    def _run_endpoint(self, ep: Endpoint, texts: list[str], ctx: EngineContext) -> list[str | None]:
        st = self._st(ep)
        if len(texts) > 1 and ep.batch and st.supports_batch is not False:
            try:
                out = self._call(ep, texts, ctx)
                if self._aligned(out, len(texts)):
                    st.supports_batch = True
                    return out
                st.supports_batch = False                    # misaligned answer: never trust batching on this endpoint
            except BadResponseError:
                st.supports_batch = False
        if len(texts) == 1:
            return self._call(ep, texts, ctx)
        futures = [_POOL.submit(self._call, ep, [t], ctx) for t in texts]
        out: list[str | None] = []
        error: Exception | None = None
        for f in futures:
            try:
                out.append(f.result()[0])
            except Exception as exc:                         # keep the good sentences; decide after collecting all
                error = error or exc
                out.append(None)
        if error is not None:
            if isinstance(error, (Cancelled, RateLimitError, AuthError)) or not any(out):
                raise error
        return out


# --------------------------------------------------------------------------------------------------
_GOOGLE_LANG = {"zh": "zh-CN"}


@register
class GoogleFreeEngine(_WebChain):
    id, label = "google_free", "Google Translate (بدون کلید)"
    HOST = "translate-pa.googleapis.com"
    GTX_HOST = "translate.googleapis.com"
    CHROME_URL = "https://translate-pa.googleapis.com/v1/translateHtml"
    GTX_URL = "https://translate.googleapis.com/translate_a/single?"

    def __init__(self, http=None, max_concurrent: int = 2, min_interval_ms: float = 60, chrome_key: str = "", **kw):
        self.chrome_key = chrome_key or CHROME_TRANSLATE_KEY
        super().__init__(http, max_concurrent, min_interval_ms, **kw)

    def _make_endpoints(self) -> list[Endpoint]:
        return [Endpoint("chrome", "مسیر اصلی", True, self._chrome), Endpoint("gtx", "مسیر جایگزین", False, self._gtx)]

    def _chrome(self, texts: list[str], ctx: EngineContext) -> list[str | None]:
        src, tgt = (_GOOGLE_LANG.get(c, c) for c in (ctx.src_lang, ctx.tgt_lang))
        headers = {"Accept": "*/*", "Accept-Language": "en-US,en;q=0.9", "Content-Type": "application/json+protobuf",
                   "X-Goog-Api-Key": self.chrome_key, "User-Agent": CHROME_UA}
        data = self.http.post_json(self.CHROME_URL, [[texts, src, tgt], "wt_lib"], headers, timeout=FAST_TIMEOUT)
        try:
            res = data[0]
            if not isinstance(res, list):
                raise TypeError
            return [html.unescape(r).strip() or None if isinstance(r, str) else None for r in res]
        except (TypeError, IndexError, KeyError):
            raise BadResponseError("پاسخ مسیر Chrome قابل خواندن نبود.") from None

    def _gtx(self, texts: list[str], ctx: EngineContext) -> list[str | None]:
        out: list[str | None] = []
        for t in texts:
            qs = urllib.parse.urlencode({"client": "gtx", "sl": ctx.src_lang, "tl": ctx.tgt_lang, "dt": "t", "q": t})
            data = self.http.get_json(self.GTX_URL + qs, timeout=FAST_TIMEOUT)
            try:
                out.append("".join(seg[0] for seg in data[0] if seg and seg[0]).strip() or None)
            except (TypeError, IndexError, KeyError):
                raise BadResponseError("پاسخ gtx قابل خواندن نبود.") from None
        return out

    def warm(self) -> None:
        self.http.warm("https://translate-pa.googleapis.com/")


@register
class YandexFreeEngine(_WebChain):
    id, label = "yandex_free", "Yandex Translate (بدون کلید، غیررسمی)"
    HOST = "browser.translate.yandex.net"
    URL = "https://browser.translate.yandex.net/api/v1/tr.json/translate"

    def _make_endpoints(self) -> list[Endpoint]:
        return [Endpoint("browser", "مسیر اصلی", True, self._browser)]

    def _browser(self, texts: list[str], ctx: EngineContext) -> list[str | None]:
        params = [("lang", f"{ctx.src_lang}-{ctx.tgt_lang}"), ("srv", "browser_video_translation")] + [("text", t) for t in texts]
        data = self.http.post_form(self.URL, data={"maxRetryCount": 2, "fetchAbortTimeout": 500}, params=params,
                                   headers={"User-Agent": CHROME_UA}, timeout=FAST_TIMEOUT)
        try:
            if isinstance(data, dict) and data.get("code", 200) != 200:
                raise BadResponseError(f"Yandex کد {data.get('code')}: {data.get('message', '')}")
            res = data["text"]
            return [r.strip() or None if isinstance(r, str) else None for r in res]
        except (TypeError, KeyError):
            raise BadResponseError("پاسخ Yandex قابل خواندن نبود.") from None
