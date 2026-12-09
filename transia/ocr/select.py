"""Pick the best OCR provider by MEASURING it, and verify it reads correctly.

Why: DirectML/CUDA are not always faster for small, variable-sized subtitle crops,
and a broken GPU driver can return garbage without raising. So at first start (and
whenever the installed providers change) every candidate reads a synthetic subtitle
image; a candidate is accepted only if the text comes out right, and the fastest
accepted one wins. The result is cached in settings.
"""
from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .base import OcrEngine
from .rapid import RapidOcrEngine, available_providers

log = logging.getLogger("transia.ocr")
EXPECTED = ("where", "going")                 # words the benchmark image must yield


def benchmark_image() -> np.ndarray:
    import cv2
    img = np.full((96, 900, 3), (55, 40, 35), np.uint8)
    cv2.putText(img, "JASON: Where are you going?", (18, 62), cv2.FONT_HERSHEY_DUPLEX, 1.5,
                (255, 255, 255), 3, cv2.LINE_AA)
    return img


@dataclass
class Candidate:
    provider: str
    ok: bool = False
    median_ms: float = float("inf")
    text: str = ""
    error: str = ""


@dataclass
class Selection:
    engine: OcrEngine | None
    provider: str
    candidates: list[Candidate] = field(default_factory=list)
    from_cache: bool = False

    def summary(self) -> str:
        parts = []
        for c in self.candidates:
            parts.append(f"{c.provider}: {'%.0f ms' % c.median_ms if c.ok else 'ناموفق (' + (c.error or 'خروجی نادرست') + ')'}")
        return " | ".join(parts)


def _measure(provider: str, factory: Callable[[str], OcrEngine], image: np.ndarray, runs: int) -> tuple[Candidate, OcrEngine | None]:
    cand = Candidate(provider)
    try:
        eng = factory(provider)
        if provider != "cpu" and getattr(eng, "active", provider) != provider:
            cand.error = "روی CPU برگشت"                       # silent fallback => not really that provider
            return cand, None
        eng.read(image)                                       # warm-up (model load, graph compile)
        times, text = [], ""
        for _ in range(runs):
            r = eng.read(image)
            times.append(r.elapsed_ms)
            text = r.text
        cand.text = text
        cand.ok = all(w in text.lower() for w in EXPECTED)
        cand.median_ms = statistics.median(times)
        if not cand.ok:
            cand.error = "متن اشتباه خوانده شد"
        return cand, eng
    except Exception as exc:                                  # driver / DLL / CUDA problems
        cand.error = str(exc)[:120]
        return cand, None


def select_engine(
    preference: str = "auto", cached: dict | None = None, *,
    factory: Callable[[str], OcrEngine] = lambda p: RapidOcrEngine(provider=p),
    providers: list[str] | None = None, runs: int = 3, image: np.ndarray | None = None,
) -> Selection:
    """preference: 'auto' | 'cpu' | 'dml' | 'cuda'. ``cached`` = {'signature': [...], 'provider': 'dml'}."""
    have = providers if providers is not None else available_providers()
    signature = sorted(have)
    img = image if image is not None else benchmark_image()

    if preference != "auto":
        order = [preference, "cpu"] if preference != "cpu" else ["cpu"]
    elif cached and cached.get("signature") == signature and cached.get("provider") in have:
        order = [cached["provider"], "cpu"] if cached["provider"] != "cpu" else ["cpu"]
        cand, eng = _measure(order[0], factory, img, 1)
        if cand.ok and eng is not None:                       # cached choice still works
            return Selection(eng, order[0], [cand], from_cache=True)
        order = ["cpu"]
    else:
        order = [p for p in have] or ["cpu"]
        if "cpu" not in order:
            order.append("cpu")

    results: list[Candidate] = []
    engines: dict[str, OcrEngine] = {}
    for prov in dict.fromkeys(order):
        if prov != "cpu" and prov not in have:
            results.append(Candidate(prov, error="روی این سیستم در دسترس نیست"))
            continue
        cand, eng = _measure(prov, factory, img, runs)
        results.append(cand)
        if cand.ok and eng is not None:
            engines[prov] = eng
    if not engines:
        return Selection(None, "none", results)
    if preference != "auto" and preference in engines:
        best = preference
    else:
        best = min(engines, key=lambda p: next(c.median_ms for c in results if c.provider == p))
    return Selection(engines[best], best, results)


def cache_entry(sel: Selection, have: list[str]) -> dict:
    return {"signature": sorted(have), "provider": sel.provider}
