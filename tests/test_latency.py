"""Latency-related behaviour: connection reuse, parallel Google requests, the polling pace and the timing breakdown."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest

from transia.core.regions import Monitor, region_from_pixels
from transia.core.runner import LiveRunner, RunnerEvents
from transia.core.service import TranslationService
from transia.core.tm import TranslationMemory
from transia.engines import EngineContext
from transia.engines.errors import NetworkError
from transia.engines.http import HttpClient
from tests.test_runner import FakeCapture, FakeOcr, Stub, noise

MON = [Monitor(0, 0, 0, 1920, 1080)]


class Srv:
    """HTTP/1.1 server that counts TCP connections and can delay responses."""

    def __init__(self, delay=0.0, body=None):
        outer = self
        self.connections, self.requests, self.delay, self.active, self.peak = 0, 0, delay, 0, 0
        self.body = body or {"ok": True}
        self._lock = threading.Lock()

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                with outer._lock:
                    outer.connections += 1

            def log_message(self, *a): pass

            def _reply(self):
                with outer._lock:
                    outer.requests += 1
                    outer.active += 1
                    outer.peak = max(outer.peak, outer.active)
                time.sleep(outer.delay)
                data = json.dumps(outer.body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                with outer._lock:
                    outer.active -= 1

            def do_GET(self): self._reply()

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                self._reply()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


def test_http_client_reuses_one_connection_for_many_requests():
    srv = Srv()
    try:
        c = HttpClient()
        for _ in range(6):
            assert c.get_json(srv.url + "/x") == {"ok": True}
        c.post_json(srv.url + "/y", {"a": 1})
        assert srv.requests == 7 and srv.connections == 1            # one handshake, not seven
        assert c.warm(srv.url + "/")                                  # HEAD is fine too
    finally:
        srv.close()


def test_http_client_recovers_when_the_server_closes_an_idle_connection():
    """Server closes the connection after each response (like many proxies do after an idle period):
    the pooled socket is dead at the next request; the client must transparently reconnect."""
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *a): pass
        def do_GET(self):
            data = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))                # keep-alive promised ...
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True                                       # ... but the socket is dropped right away
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = HttpClient()
        url = f"http://127.0.0.1:{srv.server_port}/x"
        for _ in range(4):
            assert c.get_json(url) == {"ok": True}
    finally:
        srv.shutdown()


def test_http_client_fast_failures_and_status_mapping():
    c = HttpClient(timeout=(0.5, 0.5))
    t0 = time.time()
    with pytest.raises(NetworkError):
        c.get_json("http://127.0.0.1:9/none")
    assert time.time() - t0 < 3
    slow = Srv(delay=1.0)
    try:
        t0 = time.time()
        with pytest.raises(NetworkError):
            c.get_json(slow.url + "/x")                               # read timeout -> error, not a 30 s hang
        assert time.time() - t0 < 3
    finally:
        slow.close()


# ---------------- pace of the whole pipeline -------------------------------------------------------------
def test_text_reaches_the_overlay_quickly_with_default_pace():
    """Frame changes -> translation delivered. With the default 120 ms polling this must take well under a second
    (it used to be 0.7-1.4 s *before OCR even started*)."""
    cap, ocr, stub = FakeCapture(), FakeOcr(), Stub()
    shown = []
    ev = RunnerEvents(on_translation=lambda rid, res, rect, src: shown.append(time.perf_counter()))
    reg = region_from_pixels((100, 100, 400, 100), MON, "r")          # ONE region object (a new id per call would reset its state)
    runner = LiveRunner(capture=cap, ocr=ocr, service=TranslationService(lambda: stub, TranslationMemory()),
                        regions=lambda: [reg], monitors=lambda: MON, events=ev)
    cap.frame, ocr.text = noise(1), ""
    runner.start()
    try:
        time.sleep(0.6)                                               # idle: settled on an empty picture
        cap.frame, ocr.text = noise(2, True), "Where are you going?"
        t0 = time.perf_counter()
        end = time.time() + 5
        while not shown and time.time() < end:
            time.sleep(0.005)
        assert shown, "no translation delivered"
        latency = shown[0] - t0
        assert latency < 0.6, f"pipeline too slow: {latency:.2f}s"
        t = runner.last_timing
        assert set(t) == {"detect_ms", "ocr_ms", "translate_ms", "engine_ms", "total_ms", "from_bank"}
        assert t["total_ms"] >= t["ocr_ms"] + t["translate_ms"] - 5 and t["from_bank"] is False
    finally:
        runner.stop()


def test_timing_marks_bank_hits():
    cap, ocr, stub = FakeCapture(), FakeOcr(), Stub()
    shown = []
    tm = TranslationMemory()
    tm.put("Where are you going?", "کجا می‌ری؟", "en", "fa")
    ev = RunnerEvents(on_translation=lambda *a: shown.append(1))
    reg = region_from_pixels((100, 100, 400, 100), MON, "r")
    runner = LiveRunner(capture=cap, ocr=ocr, service=TranslationService(lambda: stub, tm),
                        regions=lambda: [reg], monitors=lambda: MON, events=ev)
    cap.frame, ocr.text = noise(2, True), "Where are you going?"
    runner.start()
    try:
        end = time.time() + 5
        while not shown and time.time() < end:
            time.sleep(0.01)
        assert runner.last_timing["from_bank"] is True and runner.last_timing["engine_ms"] == 0.0 and stub.calls == []
    finally:
        runner.stop()


def test_tm_hit_counter_is_batched_but_never_lost(tmp_path):
    tm = TranslationMemory(tmp_path / "t.sqlite")
    tm.put("Hello there", "سلام", "en", "fa")
    for _ in range(7):
        tm.get("hello there", "en", "fa")
    assert tm.get("Hello there", "en", "fa").hits == 8               # visible immediately, even before the flush
    tm.close()
    assert TranslationMemory(tmp_path / "t.sqlite").search("")[0].hits == 8      # persisted at close
