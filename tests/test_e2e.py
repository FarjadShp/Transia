"""Whole app, real parts wherever possible:
real RapidOCR on a rendered subtitle  ->  real LiveRunner  ->  real HttpClient talking to a local
OpenAI-compatible server (what Ollama / LM Studio expose)  ->  real TM  ->  real overlay window.
Only the screen capture is faked (it returns the rendered image)."""
import glob
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
import pytest

pytest.importorskip("rapidocr_onnxruntime")
pytest.importorskip("PySide6")
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.test_app import pump_until  # noqa: E402
from tests.test_hotkeys import FakeApi  # noqa: E402
from tests.test_runner import FakeCapture  # noqa: E402
from transia.app import TransiaApp  # noqa: E402
from transia.core.regions import Monitor, region_from_pixels  # noqa: E402
from transia.ocr.rapid import RapidOcrEngine  # noqa: E402

FONTS = glob.glob("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf") + glob.glob("C:/Windows/Fonts/arialbd.ttf")
pytestmark = pytest.mark.skipif(not FONTS, reason="no test font")
MON = [Monitor(0, 0, 0, 1920, 1080)]

DICT = {"where are you going?": "کجا داری می‌ری؟", "stay here.": "همین‌جا بمون."}


class Server:
    def __init__(self):
        outer = self
        self.calls, self.fail = [], False

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.calls.append(body)
                if outer.fail:
                    self.send_response(500); self.end_headers(); self.wfile.write(b"down"); return
                items = json.loads(body["messages"][1]["content"])
                out = {"translations": [{"id": i["id"], "text": DICT.get(i["text"].lower(), "؟؟ " + i["text"])} for i in items]}
                payload = json.dumps({"choices": [{"message": {"content": "<think>hmm</think>" + json.dumps(out, ensure_ascii=False)}}]}).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(payload)
        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/v1"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


def settle(seconds):
    """Let worker threads run (QTest.qWait alone would starve them: it holds the GIL)."""
    import time
    end = time.time() + seconds
    while time.time() < end:
        QTest.qWait(10)
        time.sleep(0.01)


def render(*rows):
    img = Image.new("RGB", (1000, 40 + 60 * len(rows)), (35, 40, 55))
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONTS[0], 34)
    for i, r in enumerate(rows):
        d.text((20, 12 + 60 * i), r, font=f, fill=(255, 255, 255))
    return np.asarray(img)[:, :, ::-1].copy()


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_complete_flow_with_real_ocr_real_http_real_overlay(tmp_path, qapp):
    srv = Server()
    cap = FakeCapture()
    app = TransiaApp(tmp_path, capture=cap, ocr_engine=RapidOcrEngine("cpu"), hotkey_api_factory=lambda: FakeApi(),
                     monitors=lambda: MON)
    try:
        s = app.settings
        s.set("general.engine", "local_ai", save=False)
        s.set("engines.local_ai.base_url", srv.url, save=False)
        s.set("engines.local_ai.model", "qwen-test", save=False)
        s.set("speakers.colors", {"Jason": "#4fd1ff"}, save=False)
        s.set("ocr.poll_ms", 40, save=False)
        app.runner.poll_s = 0.04
        app.regions.add(region_from_pixels((100, 700, 1000, 160), MON, "sub"))

        # ---- 1. dialogue appears ----------------------------------------------------------------
        cap.frame = render("JASON: Where are you going?")
        assert app.start_live()
        assert pump_until(lambda: app.overlay.windows, 15), app.runner.errors
        win = next(iter(app.overlay.windows.values()))
        assert win.isVisible() and win._img.width() > 100
        assert len(srv.calls) == 1
        req = srv.calls[0]
        assert req["model"] == "qwen-test" and req["response_format"] == {"type": "json_object"}
        assert "Persian" in req["messages"][0]["content"] and "where are you going" in req["messages"][1]["content"].lower()
        tm = app.service.write_tm
        assert tm.count() == 1 and tm.search("")[0].translation == "کجا داری می‌ری؟" and tm.search("")[0].engine == "local_ai"
        assert "\u200c" in tm.search("")[0].translation                                  # Persian half-space survived the whole chain

        # ---- 2. same text, static screen: no new OCR-driven request ----------------------------------
        settle(1.0)
        assert len(srv.calls) == 1

        # ---- 3. new dialogue -> exactly one more request ----------------------------------------------
        cap.frame = render("JASON: Stay here.")
        assert pump_until(lambda: len(srv.calls) == 2, 15) and pump_until(lambda: tm.count() == 2, 5)

        # ---- 4. the first line again: served from the bank, no request ---------------------------------
        cap.frame = render("JASON: Where are you going?")
        assert pump_until(lambda: app.service.stats["tm_hits"] >= 1, 15)
        settle(0.5)
        assert len(srv.calls) == 2

        # ---- 5. text disappears -> translation removed ----------------------------------------------------
        cap.frame = np.full_like(cap.frame, 35)
        assert pump_until(lambda: not app.overlay.windows, 15)

        # ---- 6. server goes down: bank keeps working, new text fails softly --------------------------------
        srv.fail = True
        cap.frame = render("JASON: Stay here.")
        assert pump_until(lambda: app.overlay.windows, 15)                                # from the bank
        n = len(srv.calls)
        cap.frame = render("A completely new sentence.")
        assert pump_until(lambda: app.service.last_error, 15)
        assert "500" in app.service.last_error
        assert not any(w.isVisible() and w._img is not None and "completely" in str(w) for w in app.overlay.windows.values())
        assert app.live                                                                   # nothing crashed
        app.stop_live()
    finally:
        app.shutdown()
        srv.close()
