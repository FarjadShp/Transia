from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import numpy as np


@dataclass
class OcrLine:
    text: str
    box: tuple[int, int, int, int]      # x, y, w, h inside the captured region (pixels)
    confidence: float


@dataclass
class OcrResult:
    lines: list[OcrLine] = field(default_factory=list)
    elapsed_ms: float = 0.0

    @property
    def text(self) -> str:
        return "\n".join(l.text for l in self.lines)


class OcrEngine(ABC):
    name = ""

    @abstractmethod
    def read(self, frame: np.ndarray) -> OcrResult:
        """frame: BGR uint8 HxWx3."""

    def info(self) -> str:
        return self.name


def _rows(lines: list[OcrLine]) -> list[list[OcrLine]]:
    if not lines:
        return []
    lines = sorted(lines, key=lambda l: (l.box[1] + l.box[3] / 2))
    rows: list[list[OcrLine]] = [[lines[0]]]
    for l in lines[1:]:
        ref = rows[-1][0]
        if abs((l.box[1] + l.box[3] / 2) - (ref.box[1] + ref.box[3] / 2)) < 0.5 * max(l.box[3], ref.box[3]):
            rows[-1].append(l)
        else:
            rows.append([l])
    return [sorted(r, key=lambda l: l.box[0]) for r in rows]


def order_lines(lines: list[OcrLine], gap_factor: float = 2.5) -> list[OcrLine]:
    """Reading order AND word->line merging.

    Detectors often return single words (``are`` / ``you`` / ``going?``). Words on one visual
    row are joined with spaces; a gap wider than ``gap_factor`` x text height starts a new
    segment (e.g. two separate HUD labels on the same row). Rows are then separate lines.
    """
    out: list[OcrLine] = []
    for row in _rows(lines):
        cur = [row[0]]
        for l in row[1:]:
            prev = cur[-1]
            gap = l.box[0] - (prev.box[0] + prev.box[2])
            if gap > gap_factor * max(prev.box[3], l.box[3]):
                out.append(_merge(cur))
                cur = [l]
            else:
                if gap < 0:                                  # overlapping detector boxes read the same word twice
                    cur[-1] = _drop_overlap_duplicate(prev, l)
                cur.append(l)
        out.append(_merge(cur))
    return out


def _merge(parts: list[OcrLine]) -> OcrLine:
    if len(parts) == 1:
        return parts[0]
    x0 = min(p.box[0] for p in parts)
    y0 = min(p.box[1] for p in parts)
    x1 = max(p.box[0] + p.box[2] for p in parts)
    y1 = max(p.box[1] + p.box[3] for p in parts)
    return OcrLine(" ".join(p.text.strip() for p in parts), (x0, y0, x1 - x0, y1 - y0),
                   min(p.confidence for p in parts))


def _drop_overlap_duplicate(prev: OcrLine, nxt: OcrLine) -> OcrLine:
    """Boxes that physically overlap can both contain the same word, e.g. ``... Where a`` + ``are you``
    (the ``a`` is the start of ``are``). Remove the trailing fragment of ``prev`` when it is a prefix of
    (or equal to) the first word of ``nxt``. Only ever applied when the boxes overlap."""
    words, nwords = prev.text.split(), nxt.text.split()
    if len(words) < 2 or not nwords:
        return prev
    last, first = words[-1].strip(".,!?;:").casefold(), nwords[0].strip(".,!?;:").casefold()
    if last and first.startswith(last):
        return OcrLine(" ".join(words[:-1]), prev.box, prev.confidence)
    return prev
