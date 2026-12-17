"""Two threads must never run the OCR model at the same time (native access violation in onnxruntime otherwise)."""
import threading
import time

import numpy as np

from transia.ocr.rapid import RapidOcrEngine


def test_concurrent_reads_are_serialized():
    eng = RapidOcrEngine.__new__(RapidOcrEngine)
    eng.min_confidence, eng.upscale_below = 0.5, 24
    state = {"now": 0, "max": 0}

    def fake(img):
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        time.sleep(0.03)
        state["now"] -= 1
        return None

    eng._engine = fake
    eng._parse = lambda raw, scale: []
    frame = np.zeros((40, 100, 3), dtype=np.uint8)
    ts = [threading.Thread(target=eng.read, args=(frame,)) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert state["max"] == 1
