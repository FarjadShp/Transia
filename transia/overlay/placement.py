"""Where a translation goes. Pure geometry (physical pixels) -> fully unit-testable."""
from __future__ import annotations

Rect = tuple[int, int, int, int]       # left, top, width, height


def max_text_width(mode: str, region: Rect, bounds: Rect, frac: float) -> int:
    if mode == "fixed_bottom":
        return int(bounds[2] * frac)
    # follow the region width, but never become a narrow column (tiny regions around one word)
    return int(min(bounds[2] * 0.95, max(region[2] * frac, bounds[2] * 0.35)))


def compute_placement(mode: str, region: Rect, size: tuple[int, int], bounds: Rect, gap: int = 6) -> tuple[int, int]:
    """Top-left of the subtitle window, clamped inside ``bounds`` (the monitor)."""
    rl, rt, rw, rh = region
    w, h = size
    bl, bt, bw, bh = bounds
    if mode == "below":
        x, y = rl + (rw - w) // 2, rt + rh + gap
        if y + h > bt + bh:                                  # no room below: flip above
            y = rt - h - gap
    elif mode == "above":
        x, y = rl + (rw - w) // 2, rt - h - gap
        if y < bt:
            y = rt + rh + gap
    elif mode == "fixed_bottom":
        x, y = bl + (bw - w) // 2, bt + bh - h - int(bh * 0.05)
    else:                                                    # cover: centred on the original text
        x, y = rl + (rw - w) // 2, rt + (rh - h) // 2
    x = max(bl, min(x, bl + bw - w))
    y = max(bt, min(y, bt + bh - h))
    return int(x), int(y)
