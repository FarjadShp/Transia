"""Google (Chrome endpoint + gtx fallback) and Yandex: request formats, rate gate, failover, cool-downs, cancellation."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from transia.core.engine_factory import build_engine
from transia.core.service import TranslationService
from transia.core.tm import TranslationMemory
from transia.engines import EngineContext
from transia.engines.errors import AuthError, BadResponseError, Cancelled, NetworkError, RateLimitError, ServerError
from transia.engines.http import HttpClient
from transia.engines.webtranslate import (CHROME_TRANSLATE_KEY, GoogleFreeEngine, RateGate, YandexFreeEngine,
                                          reset_shared_state)


class Clock:
    def __init__(self):
        self.t, self.lock, self.sleeps = 1000.0, threading.Lock(), []

    def __call__(self):
        return self.t

    def sleep(self, s):
        with self.lock:
            self.sleeps.append(s)
            self.t += s


class Net:
    """Scripted transport: ``route(kind, url, payload)`` returns JSON or raises."""

    def __init__(self, route):
        self.route, self.calls = route, []

    def post_json(self, url, body, headers=None, timeout=None):
        self.calls.append(("chrome" if "translate-pa" in url else "post", url, body, headers or {}))
        return self.route("chrome", url, body)

    def get_json(self, url, headers=None, timeout=None):
        self.calls.append(("gtx", url, None, headers or {}))
        return self.route("gtx", url, None)

    def post_form(self, url, data=None, params=None, headers=None, timeout=None):
        self.calls.append(("yandex", url, {"data": data, "params": params}, headers or {}))
        return self.route("yandex", url, {"data": data, "params": params})

    def warm(self, url, timeout=None):
        return True

    def n(self, kind):
        return sum(1 for c in self.calls if c[0] == kind)


def gtx_answer(text):
    return [[[f"{text}→", text, None, None, 1]], None, "en"]


def make_google(route, **kw):
    clk = Clock()
    net = Net(route)
    eng = GoogleFreeEngine(net, 2, 0, clock=clk, sleep=clk.sleep, rng=lambda: 0.5, states={},
                           gate=RateGate(2, 0, clk, clk.sleep), **kw)
    return eng, net, clk


CTX = EngineContext()


# ---------------- request/response formats ---------------------------------------------------------
def test_google_chrome_request_format_and_one_request_for_a_whole_dialogue():
    def route(kind, url, body):
        assert kind == "chrome"
        return [["Where &amp; why? &#39;ok&#39;", "همین‌جا بمون"], ["en", "en"]]
    eng, net, _ = make_google(route)
    out = eng.translate_batch(["Where are you?", "Stay here."], CTX)
    assert out == ["Where & why? 'ok'", "همین‌جا بمون"]                 # HTML entities decoded
    assert len(net.calls) == 1                                              # ONE request for two sentences
    kind, url, body, headers = net.calls[0]
    assert url == "https://translate-pa.googleapis.com/v1/translateHtml"
    assert body == [[["Where are you?", "Stay here."], "en", "fa"], "wt_lib"]
    assert headers["Content-Type"] == "application/json+protobuf" and headers["X-Goog-Api-Key"] == CHROME_TRANSLATE_KEY
    assert "Chrome" in headers["User-Agent"] and CHROME_TRANSLATE_KEY not in url               # key in the header only


def test_google_language_mapping_and_custom_key():
    eng, net, _ = make_google(lambda k, u, b: [["x"], ["en"]], chrome_key="MYKEY")
    eng.translate_batch(["hello"], EngineContext(src_lang="en", tgt_lang="zh"))
    assert net.calls[0][2][0][1:] == ["en", "zh-CN"] and net.calls[0][3]["X-Goog-Api-Key"] == "MYKEY"


def test_misaligned_batch_answer_is_rejected_remembered_and_singles_are_used():
    def route(kind, url, body):
        texts = body[0][0]
        return [["only-one"], ["en"]] if len(texts) > 1 else [[f"T:{texts[0]}"], ["en"]]
    eng, net, _ = make_google(route)
    out = eng.translate_batch(["a one", "b two", "c three"], CTX)
    assert out == ["T:a one", "T:b two", "T:c three"]                      # never the misaligned list
    first = len(net.calls)
    assert first == 1 + 3                                                   # 1 rejected batch + 3 singles
    eng.translate_batch(["d four", "e five"], CTX)
    assert len(net.calls) - first == 2                                      # remembered: no more batch attempts


def test_batch_support_is_verified_once_and_reused():
    eng, net, _ = make_google(lambda k, u, b: [[f"T:{t}" for t in b[0][0]], ["en"] * len(b[0][0])])
    eng.translate_batch(["a one", "b two"], CTX)
    eng.translate_batch(["c three", "d four", "e five"], CTX)
    assert len(net.calls) == 2 and eng.states["google_free:chrome"].supports_batch is True


# ---------------- failover, cool-downs, health ------------------------------------------------------
def test_429_blocks_chrome_uses_gtx_at_once_then_recovers_after_the_cooldown():
    state = {"chrome_limited": True}

    def route(kind, url, body):
        if kind == "chrome":
            if state["chrome_limited"]:
                raise RateLimitError("429")
            return [[f"C:{t}" for t in body[0][0]], ["en"]]
        return gtx_answer("g")
    eng, net, clk = make_google(route)
    assert eng.translate_batch(["hello world"], CTX) == ["g→"]               # same call: transparently served by gtx
    assert net.n("chrome") == 1 and net.n("gtx") == 1
    assert eng.states["google_free:chrome"].blocked_until > clk.t and eng.states["google_free:chrome"].rate_limited == 1
    clk.t += 1
    eng.translate_batch(["another one"], CTX)
    assert net.n("chrome") == 1                                              # blocked: not even tried (no hammering)
    assert "مسدود" in eng.health()
    clk.t += 20
    state["chrome_limited"] = False
    assert eng.translate_batch(["third one"], CTX) == ["C:third one"]       # cool-down over: back on the primary
    assert eng.states["google_free:chrome"].streak == 0 and eng.active == "chrome"


def test_cooldown_grows_with_repeated_429_and_honours_retry_after():
    def route(kind, url, body):
        raise RateLimitError("429", retry_after=37) if kind == "chrome" else RateLimitError("429 too")
    eng, net, clk = make_google(route)
    with pytest.raises(RateLimitError) as e:
        eng.translate_batch(["hello"], CTX)
    assert eng.states["google_free:chrome"].blocked_until == pytest.approx(clk.t + 37)       # Retry-After wins
    assert e.value.retry_after and e.value.retry_after >= 1                                  # tells the service how long to wait
    clk.t += 38
    with pytest.raises(RateLimitError):
        eng.translate_batch(["hello again"], CTX)
    st = eng.states["google_free:gtx"]
    assert st.streak == 2 and st.blocked_until - clk.t == pytest.approx(30)                  # 15 s -> 30 s exponential


def test_all_endpoints_blocked_raises_without_any_request():
    eng, net, clk = make_google(lambda k, u, b: (_ for _ in ()).throw(RateLimitError("429")))
    with pytest.raises(RateLimitError):
        eng.translate_batch(["x one"], CTX)
    n = len(net.calls)
    with pytest.raises(RateLimitError) as e:
        eng.translate_batch(["x two"], CTX)
    assert len(net.calls) == n and e.value.retry_after >= 1


def test_network_failure_on_primary_fails_over_and_transient_error_is_retried_once():
    attempts = {"gtx": 0}

    def route(kind, url, body):
        if kind == "chrome":
            raise NetworkError("blocked in this country")
        attempts["gtx"] += 1
        if attempts["gtx"] == 1:
            raise ServerError("503")
        return gtx_answer("ok")
    eng, net, clk = make_google(route)
    assert eng.translate_batch(["hello there"], CTX) == ["ok→"]
    assert attempts["gtx"] == 2 and net.n("chrome") == 2                     # chrome: 1 try + 1 quick retry; gtx: retried after 503
    assert 0.2 < sum(clk.sleeps) < 1.5                                       # short, jittered backoffs happened (no long stalls)


def test_auth_errors_are_not_failed_over():
    eng, net, _ = make_google(lambda k, u, b: (_ for _ in ()).throw(AuthError("403")))
    with pytest.raises(AuthError):
        eng.translate_batch(["hello"], CTX)
    assert len(net.calls) == 1


def test_bad_json_from_primary_falls_back():
    def route(kind, url, body):
        return {"weird": 1} if kind == "chrome" else gtx_answer("z")
    eng, *_ = make_google(route)
    assert eng.translate_batch(["hello"], CTX) == ["z→"]


# ---------------- cancellation -----------------------------------------------------------------------
def test_cancelled_requests_make_no_network_call():
    eng, net, _ = make_google(lambda k, u, b: [["x"], ["en"]])
    with pytest.raises(Cancelled):
        eng.translate_batch(["hello"], EngineContext(is_current=lambda: False))
    assert net.calls == []


def test_backoff_wait_stops_when_text_disappears():
    calls = {"n": 0}
    alive = {"v": True}

    def route(kind, url, body):
        calls["n"] += 1
        alive["v"] = False                                                   # the text vanishes while the first try fails
        raise ServerError("503")
    eng, net, clk = make_google(route)
    with pytest.raises(Cancelled):
        eng.translate_batch(["hello"], EngineContext(is_current=lambda: alive["v"]))
    assert calls["n"] == 1                                                   # no retry for text nobody sees anymore


def test_service_treats_cancel_as_silent_and_429_as_a_timed_breaker():
    from transia.engines.base import TranslationEngine
    t = {"now": 0.0}

    class E(TranslationEngine):
        id = "e"
        def __init__(self, exc): super().__init__(); self.exc = exc
        def translate_batch(self, texts, ctx): raise self.exc

    svc = TranslationService(lambda: eng, TranslationMemory(), clock=lambda: t["now"], breaker_threshold=3)
    eng = E(Cancelled("cancelled"))
    r = svc.translate_block("Hello there friend.")
    assert r.error == "cancelled" and svc.stats["errors"] == 0 and not svc.breaker_open()
    eng = E(RateLimitError("429", retry_after=12))
    r = svc.translate_block("Hello there friend.")
    assert svc.breaker_open() and "429" in (r.error or "")
    t["now"] = 13
    assert not svc.breaker_open()


# ---------------- the rate gate -------------------------------------------------------------------------
def test_gate_limits_concurrency():
    gate = RateGate(2, 0.0)
    active, peak, lock = [0], [0], threading.Lock()

    def work():
        with gate.slot():
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.05)
            with lock:
                active[0] -= 1
    ts = [threading.Thread(target=work) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert peak[0] == 2


def test_gate_spaces_request_starts():
    clk = Clock()
    gate = RateGate(4, 0.2, clk, clk.sleep)
    starts = []
    for _ in range(4):
        with gate.slot():
            starts.append(clk.t)
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert all(g >= 0.199 for g in gaps)


def test_gate_waiting_is_abortable():
    gate = RateGate(1, 0.0)
    release = threading.Event()
    holder = threading.Thread(target=lambda: (gate.slot().__enter__(), release.wait()))
    cm = gate.slot()
    cm.__enter__()                                                           # take the only slot
    alive = {"v": True}
    threading.Timer(0.1, lambda: alive.__setitem__("v", False)).start()
    t0 = time.time()
    with pytest.raises(Cancelled):
        with gate.slot(lambda: alive["v"]):
            pass
    assert time.time() - t0 < 1.5
    cm.__exit__(None, None, None)


# ---------------- Yandex ---------------------------------------------------------------------------------
def make_yandex(route):
    clk = Clock()
    net = Net(route)
    return YandexFreeEngine(net, 2, 0, clock=clk, sleep=clk.sleep, rng=lambda: 0.5, states={}, gate=RateGate(2, 0, clk, clk.sleep)), net, clk


def test_yandex_request_format_and_batch():
    eng, net, _ = make_yandex(lambda k, u, p: {"code": 200, "lang": "en-fa", "text": ["سلام", "خداحافظ"]})
    assert eng.translate_batch(["Hello", "Goodbye"], CTX) == ["سلام", "خداحافظ"]
    kind, url, payload, headers = net.calls[0]
    assert url == "https://browser.translate.yandex.net/api/v1/tr.json/translate"
    assert payload["params"] == [("lang", "en-fa"), ("srv", "browser_video_translation"), ("text", "Hello"), ("text", "Goodbye")]
    assert payload["data"] == {"maxRetryCount": 2, "fetchAbortTimeout": 500} and len(net.calls) == 1


def test_yandex_misaligned_batch_falls_back_to_singles():
    def route(kind, url, payload):
        texts = [v for k, v in payload["params"] if k == "text"]
        return {"code": 200, "text": ["merged"] if len(texts) > 1 else [f"Y:{texts[0]}"]}
    eng, net, _ = make_yandex(route)
    assert eng.translate_batch(["one a", "two b"], CTX) == ["Y:one a", "Y:two b"]


def test_yandex_error_codes_and_rate_limit():
    eng, *_ = make_yandex(lambda k, u, p: {"code": 401, "message": "Invalid key"})
    with pytest.raises(BadResponseError):
        eng.translate_batch(["Hello"], CTX)
    eng, net, clk = make_yandex(lambda k, u, p: (_ for _ in ()).throw(RateLimitError("429")))
    with pytest.raises(RateLimitError):
        eng.translate_batch(["Hello"], CTX)
    n = len(net.calls)
    with pytest.raises(RateLimitError):
        eng.translate_batch(["Hello again"], CTX)
    assert len(net.calls) == n                                               # blocked, no hammering


# ---------------- factory / opt-in -------------------------------------------------------------------------
def test_factory_requires_opt_in_and_passes_limits(tmp_path):
    from transia.core.config import Settings
    s = Settings(tmp_path / "s.json")

    class Sec:
        def get(self, k): return ""
    assert build_engine("google_free", s, Sec()) is None and build_engine("yandex_free", s, Sec()) is None
    s.set("engines.google_free.enabled", True, save=False)
    s.set("engines.google_free.max_concurrent", 1, save=False)
    s.set("engines.google_free.min_interval_ms", 200, save=False)
    s.set("engines.yandex_free.enabled", True, save=False)
    g, y = build_engine("google_free", s, Sec()), build_engine("yandex_free", s, Sec())
    assert g.unofficial and y.unofficial and g.gate.max_concurrent == 1 and g.gate.min_interval == 0.2


# ---------------- real HTTP: a rate-limiting server ----------------------------------------------------------
def test_end_to_end_against_a_server_that_returns_429_then_recovers():
    reset_shared_state()
    hits = {"chrome": 0, "gtx": 0}

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *a): pass

        def _send(self, code, body, extra=None):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n))
            hits["chrome"] += 1
            if hits["chrome"] == 1:
                self._send(429, {"error": "too many"}, {"Retry-After": "1"})
            else:
                self._send(200, [[f"فا:{t}" for t in body[0][0]], ["en"] * len(body[0][0])])

        def do_GET(self):
            hits["gtx"] += 1
            self._send(200, [[["فاگ", "x", None, None, 1]], None, "en"])
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        eng = GoogleFreeEngine(HttpClient(), 2, 0, states={})
        eng.CHROME_URL, eng.GTX_URL = base + "/v1/translateHtml", base + "/single?"
        eng.gate = RateGate(2, 0)
        assert eng.translate_batch(["Hello there"], CTX) == ["فاگ"]            # 429 -> instantly served by the fallback
        assert hits == {"chrome": 1, "gtx": 1}
        assert eng.translate_batch(["Hello again"], CTX) == ["فاگ"]            # primary still cooling down
        assert hits["chrome"] == 1
        time.sleep(1.2)                                                        # Retry-After: 1 s
        assert eng.translate_batch(["Hello world", "Stay here"], CTX) == ["فا:Hello world", "فا:Stay here"]
        assert hits["chrome"] == 2 and eng.active == "chrome"                  # back on the primary, ONE request for 2 sentences
    finally:
        srv.shutdown()
        reset_shared_state()
