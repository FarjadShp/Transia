"""Cheap change detection so OCR/translation run only when something changed.

Two independent questions (kept separate on purpose):
  1. ``is_stable``  — has the picture stopped changing between consecutive
     frames? (dialogue typed letter-by-letter, animated backgrounds)
  2. ``differs_from_last_ocr`` — does the stable picture differ from the one we
     last read? Only then is OCR worth running.
Text comparison uses edit distance so one-character OCR flicker is ignored.
"""
from __future__ import annotations

import numpy as np

try:                                                    # optional speed-up
    from rapidfuzz.distance import Levenshtein as _Lev
except Exception:                                       # pragma: no cover
    _Lev = None

from .normalize import normalize_key

GRID = (48, 96)                                         # rows x cols of the comparison thumbnail


def thumbnail(frame: np.ndarray, grid: tuple[int, int] = GRID) -> np.ndarray:
    """Grayscale block-mean thumbnail; accepts HxW, HxWx3 or HxWx4 uint8."""
    a = np.asarray(frame)
    if a.ndim == 3:
        a = a[..., :3].astype(np.float32) @ np.array([0.114, 0.587, 0.299], np.float32)  # BGR or RGB: close enough
    a = a.astype(np.float32)
    gh, gw = grid
    h, w = a.shape
    if h < gh or w < gw:                                # tiny region: pad by edge replication
        a = np.pad(a, ((0, max(0, gh - h)), (0, max(0, gw - w))), mode="edge")
        h, w = a.shape
    a = a[: h - h % gh, : w - w % gw]
    return a.reshape(gh, a.shape[0] // gh, gw, a.shape[1] // gw).mean(axis=(1, 3))


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    """1.0 = identical, 0.0 = completely different (thumbnails of equal shape)."""
    return float(1.0 - np.abs(a - b).mean() / 255.0)


def edit_distance(a: str, b: str) -> int:
    if _Lev is not None:
        return _Lev.distance(a, b)
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def text_changed(prev: str, new: str, min_distance: int = 3) -> bool:
    """True if the OCR text really changed (case/space/quote noise ignored)."""
    p, n = normalize_key(prev), normalize_key(new)
    if p == n:
        return False
    if not p or not n:                                  # appeared / disappeared
        return True
    # short strings: a 1-char change in 'No.' vs 'No!' is real; scale threshold by length
    limit = min(min_distance, max(1, min(len(p), len(n)) // 4))
    return edit_distance(p, n) >= limit


def changed_blocks(a: np.ndarray, b: np.ndarray, tol: float = 20.0) -> int:
    """Number of thumbnail cells whose brightness differs by more than ``tol`` levels.

    A GLOBAL mean difference would miss a short line of text in a wide, mostly empty region
    (the text is ~1-2% of the pixels). Counting locally-changed cells does not.
    """
    return int((np.abs(a - b) > tol).sum())


class RegionChangeGate:
    """Decides, per frame, whether to run OCR: 'skip', 'wait' or 'ocr'.

    * unstable (many cells moving between frames)  -> 'wait' (dialogue still typing / transition)
    * stable and differs from the last OCR'd image -> 'ocr'
    * stable and same as the last OCR'd image      -> 'skip' (zero cost)
    A scene that never settles (moving 3D background behind subtitles) must not block OCR
    forever: after ``max_wait`` consecutive waits we OCR anyway; the text-diff check in the
    runner then prevents re-translation.
    """

    def __init__(self, tol: float = 20.0, stable_frac: float = 0.002, change_frac: float = 0.003,
                 max_wait: int = 4):
        self.tol, self.stable_frac, self.change_frac, self.max_wait = tol, stable_frac, change_frac, max_wait
        self._prev: np.ndarray | None = None
        self._ocr_thumb: np.ndarray | None = None
        self._waits = 0

    def reset(self) -> None:
        """Call when the region moves/resizes/is re-enabled."""
        self._prev = self._ocr_thumb = None
        self._waits = 0

    def _limit(self, t: np.ndarray, frac: float, minimum: int) -> int:
        return max(minimum, int(t.size * frac))

    def decide(self, frame: np.ndarray) -> str:
        t = thumbnail(frame)
        prev, self._prev = self._prev, t
        same_shape = prev is not None and prev.shape == t.shape
        stable = same_shape and changed_blocks(prev, t, self.tol) <= self._limit(t, self.stable_frac, 2)
        if not stable:
            self._waits += 1
            if same_shape and self._waits > self.max_wait:      # never settles: read it anyway
                self._waits = 0
                return "ocr"
            return "wait"
        self._waits = 0
        if self._ocr_thumb is None or self._ocr_thumb.shape != t.shape:
            return "ocr"
        return "ocr" if changed_blocks(self._ocr_thumb, t, self.tol) >= self._limit(t, self.change_frac, 3) else "skip"

    def mark_ocr_done(self, frame: np.ndarray) -> None:
        self._ocr_thumb = thumbnail(frame)
