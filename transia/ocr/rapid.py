"""RapidOCR (PP-OCR on ONNX Runtime) with settings tuned for game subtitles.

Measured on rendered subtitle images (same machine, same models):
  default RapidOCR settings : 0.9-3.2 s per read, words glued together or mis-read
  tuned (this module)       : 0.10-0.26 s per read, all test lines correct
The defaults upscale every image until its SHORT side is >= 736 px
(``limit_type=min``) and run a 180-degree classifier; neither helps game text.

Preferred package: ``rapidocr_onnxruntime`` (models are bundled -> works offline, no
first-run download). ``rapidocr`` v3 is supported as a fallback.

Providers: ``cpu`` | ``dml`` (DirectML: any Windows GPU, no CUDA install) | ``cuda``
(needs onnxruntime-gpu + CUDA/cuDNN). The provider ACTUALLY in use is read back from
the ONNX sessions, because RapidOCR silently falls back to CPU when a GPU one is missing.
"""
from __future__ import annotations

import logging
import threading
import time

import numpy as np

from .base import OcrEngine, OcrLine, OcrResult, order_lines

logging.getLogger("OrtInferSession").setLevel(logging.ERROR)     # its fallback chatter is noise in our UI

PROVIDER_NAMES = {"CPUExecutionProvider": "cpu", "DmlExecutionProvider": "dml", "CUDAExecutionProvider": "cuda"}
ORT_NAMES = {"cpu": "CPUExecutionProvider", "dml": "DmlExecutionProvider", "cuda": "CUDAExecutionProvider"}

TUNED = dict(limit_type="max", limit_side_len=960, use_cls=False, text_score=0.5)


class OcrUnavailable(Exception):
    pass


def available_providers() -> list[str]:
    """Providers (our names) the installed onnxruntime offers, best first."""
    try:
        import onnxruntime
        have = onnxruntime.get_available_providers()
    except Exception:
        return []
    return [n for n in ("cuda", "dml", "cpu") if ORT_NAMES[n] in have]


class RapidOcrEngine(OcrEngine):
    name = "rapidocr"

    _infer_lock = threading.Lock()      # one inference at a time, across ALL instances (see read)

    def __init__(self, provider: str = "cpu", min_confidence: float = 0.5, upscale_below: int = 24,
                 factory=None, side_len: int = TUNED["limit_side_len"]):
        self.requested = provider
        self.min_confidence, self.upscale_below, self.side_len = min_confidence, upscale_below, side_len
        self._engine, self._style = self._create(provider, factory)
        self.active = self._active_provider()

    # -- construction -------------------------------------------------------------
    def _create(self, provider: str, factory):
        if factory is not None:                                  # tests inject a fake
            return factory(provider), "v1"
        want_cuda, want_dml = provider == "cuda", provider == "dml"
        try:
            from rapidocr_onnxruntime import RapidOCR as V1
            kw = dict(det_limit_type=TUNED["limit_type"], det_limit_side_len=self.side_len,
                      use_cls=TUNED["use_cls"], text_score=TUNED["text_score"])
            if want_cuda or want_dml:
                for stage in ("det", "cls", "rec"):
                    kw[f"{stage}_use_cuda"], kw[f"{stage}_use_dml"] = want_cuda, want_dml
            return V1(**kw), "v1"
        except ImportError:
            pass
        try:
            from rapidocr import RapidOCR as V3
        except ImportError as exc:
            raise OcrUnavailable("RapidOCR نصب نیست (pip install rapidocr_onnxruntime).") from exc
        params = {"Det.limit_type": TUNED["limit_type"], "Det.limit_side_len": self.side_len,
                  "Global.use_cls": TUNED["use_cls"], "Global.text_score": TUNED["text_score"]}
        if want_cuda:
            params["EngineConfig.onnxruntime.use_cuda"] = True
        if want_dml:
            params["EngineConfig.onnxruntime.use_dml"] = True
        return V3(params=params), "v3"

    def _active_provider(self) -> str:
        """What the ONNX sessions REALLY run on (det and rec must agree to count as GPU)."""
        found = []
        for stage in ("text_det", "text_rec"):
            obj = getattr(self._engine, stage, None)
            for path in (("infer", "session", "session"), ("infer", "session"), ("session", "session"), ("session",)):
                cur = obj
                try:
                    for p in path:
                        cur = getattr(cur, p)
                except AttributeError:
                    continue
                if hasattr(cur, "get_providers"):
                    found.append(PROVIDER_NAMES.get(cur.get_providers()[0], "cpu"))
                    break
        if not found:
            return "cpu" if self.requested == "cpu" else "unknown"
        return found[0] if all(f == found[0] for f in found) else "cpu"

    def info(self) -> str:
        label = {"cpu": "CPU", "dml": "GPU (DirectML)", "cuda": "GPU (CUDA)"}.get(self.active, self.active)
        return f"RapidOCR · {label}"

    # -- inference ------------------------------------------------------------------
    def read(self, frame: np.ndarray) -> OcrResult:
        t0 = time.perf_counter()
        img, scale = self._prepare(frame)
        # The ONNX sessions are shared and not safe for two simultaneous runs: the live loop and "translate once" (another
        # thread) calling at the same moment crashed the whole process with a native access violation (crash.log).
        with self._infer_lock:
            raw = self._engine(img)
        lines = [l for l in self._parse(raw, scale) if l.confidence >= self.min_confidence and l.text.strip()]
        return OcrResult(order_lines(lines), (time.perf_counter() - t0) * 1000)

    def _prepare(self, frame: np.ndarray):
        """Very thin strips (< ``upscale_below`` px) are enlarged so glyphs are not a few pixels tall.
        Normal subtitle strips must NOT be upscaled: that is exactly what made the default slow."""
        h = frame.shape[0]
        if h < self.upscale_below:
            import cv2
            return cv2.resize(frame, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), 2.0
        return frame, 1.0

    def _parse(self, raw, scale: float) -> list[OcrLine]:
        out: list[OcrLine] = []
        if self._style == "v3" and not isinstance(raw, tuple):
            txts = getattr(raw, "txts", None)
            if not txts:
                return out
            for box, txt, sc in zip(raw.boxes, txts, raw.scores):
                out.append(OcrLine(str(txt), _bbox(box, scale), float(sc)))
            return out
        result = raw[0] if isinstance(raw, tuple) else raw
        for item in result or []:
            out.append(OcrLine(str(item[1]), _bbox(item[0], scale), float(item[2])))
        return out


def _bbox(poly, scale: float) -> tuple[int, int, int, int]:
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    x0, y0, x1, y1 = min(xs) / scale, min(ys) / scale, max(xs) / scale, max(ys) / scale
    return int(x0), int(y0), int(x1 - x0), int(y1 - y0)
