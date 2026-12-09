"""Translation regions: stored RESOLUTION-INDEPENDENT, resolved to pixels on use.

A region is kept as fractions (0..1) of a monitor, so it survives resolution,
DPI and window-mode changes. ``resolve`` converts to physical pixels for the
current monitor layout (from the OS, injected so it is testable).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, asdict


@dataclass(frozen=True)
class Monitor:
    index: int
    left: int
    top: int
    width: int          # physical pixels
    height: int


@dataclass
class Region:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str = "محدوده"
    monitor: int = 0
    x: float = 0.0      # fractions of the monitor
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    enabled: bool = True
    kind: str = "persistent"     # "persistent" | "once"
    space: str = "monitor"       # "monitor": fractions of a monitor | "window": fractions of the game window's client area
    profile: str = ""            # owner game profile ("" = the default profile)

    def valid(self) -> bool:
        return (0 <= self.x < 1 and 0 <= self.y < 1 and self.w > 0.002 and self.h > 0.002
                and self.x + self.w <= 1.0001 and self.y + self.h <= 1.0001)


def region_from_pixels(rect: tuple[int, int, int, int], monitors: list[Monitor], name: str = "محدوده",
                       **kw) -> Region:
    """rect = (left, top, width, height) in virtual-desktop physical pixels (what the mouse selection yields).

    The monitor holding most of the rectangle wins; the rectangle is clamped to it.
    """
    if not monitors:
        raise ValueError("no monitors")
    l, t, w, h = rect
    best, best_area = monitors[0], -1
    for m in monitors:
        ow = min(l + w, m.left + m.width) - max(l, m.left)
        oh = min(t + h, m.top + m.height) - max(t, m.top)
        area = max(0, ow) * max(0, oh)
        if area > best_area:
            best, best_area = m, area
    x0, y0 = max(l, best.left), max(t, best.top)
    x1, y1 = min(l + w, best.left + best.width), min(t + h, best.top + best.height)
    return Region(name=name, monitor=best.index,
                  x=(x0 - best.left) / best.width, y=(y0 - best.top) / best.height,
                  w=max(0, x1 - x0) / best.width, h=max(0, y1 - y0) / best.height, **kw)


def region_from_client(rect: tuple[int, int, int, int], client: tuple[int, int, int, int],
                       name: str = "محدوده", **kw) -> Region:
    """Region relative to the game window's client area (follows the window when it moves/resizes)."""
    cl, ct, cw, ch = client
    l, t, w, h = rect
    x0, y0 = max(l, cl), max(t, ct)
    x1, y1 = min(l + w, cl + cw), min(t + h, ct + ch)
    return Region(name=name, space="window", x=(x0 - cl) / cw, y=(y0 - ct) / ch,
                  w=max(0, x1 - x0) / cw, h=max(0, y1 - y0) / ch, **kw)


def resolve(region: Region, monitors: list[Monitor],
            client: tuple[int, int, int, int] | None = None) -> tuple[int, int, int, int] | None:
    """-> (left, top, width, height) in virtual-desktop pixels.

    None if the monitor / the game window is gone (the runner then treats the text as gone).
    """
    if region.space == "window":
        if client is None or not region.valid():
            return None
        cl, ct, cw, ch = client
        left, top = cl + round(region.x * cw), ct + round(region.y * ch)
        return (left, top, max(1, min(round(region.w * cw), cl + cw - left)),
                max(1, min(round(region.h * ch), ct + ch - top)))
    mon = next((m for m in monitors if m.index == region.monitor), None)
    if mon is None or not region.valid():
        return None
    left = mon.left + round(region.x * mon.width)
    top = mon.top + round(region.y * mon.height)
    width = max(1, min(round(region.w * mon.width), mon.left + mon.width - left))
    height = max(1, min(round(region.h * mon.height), mon.top + mon.height - top))
    return left, top, width, height


class RegionStore:
    """Regions of ALL profiles live in ``Settings['regions']``; the public methods only show/modify the ACTIVE profile.

    Switching profile therefore switches regions automatically: the runner asks ``enabled()`` on every tick.
    """

    def __init__(self, settings, profile=None):
        self.settings = settings
        self._profile = profile or (lambda: settings.get("general.game", "") or "")

    # ---- raw access ---------------------------------------------------------------------------
    def _load(self) -> list[Region]:
        out = []
        for d in self.settings.get("regions", []):
            try:
                out.append(Region(**d))
            except TypeError:
                continue                                  # tolerate hand-edited / future fields
        return out

    def _write(self, regions: list[Region]) -> None:
        self.settings.set("regions", [asdict(r) for r in regions if r.kind == "persistent"])

    def migrate(self) -> None:
        """Regions saved before profiles existed have no owner: give them to the profile that is active now."""
        raw = self.settings.get("regions", [])
        if any(isinstance(d, dict) and "profile" not in d for d in raw):
            owner = self._profile()
            self.settings.set("regions", [{**d, "profile": owner} if "profile" not in d else d for d in raw])

    # ---- active profile -----------------------------------------------------------------------------
    def all(self) -> list[Region]:
        p = self._profile()
        return [r for r in self._load() if r.profile == p]

    def all_profiles(self) -> list[Region]:
        return self._load()

    def count_for(self, profile: str) -> int:
        return sum(1 for r in self._load() if r.profile == profile)

    def add(self, r: Region) -> Region:
        r.profile = self._profile()
        self._write(self._load() + [r])
        return r

    def update(self, r: Region) -> None:
        self._write([r if x.id == r.id else x for x in self._load()])

    def remove(self, region_id: str) -> None:
        self._write([x for x in self._load() if x.id != region_id])

    def remove_profile(self, profile: str) -> int:
        keep = [x for x in self._load() if x.profile != profile]
        removed = len(self._load()) - len(keep)
        self._write(keep)
        return removed

    def set_enabled(self, region_id: str, enabled: bool) -> None:
        rs = self._load()
        for x in rs:
            if x.id == region_id:
                x.enabled = enabled
        self._write(rs)

    def enabled(self) -> list[Region]:
        return [r for r in self.all() if r.enabled and r.valid()]
