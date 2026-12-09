from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SubtitleStyle:
    font: str = "Vazirmatn"
    size: int = 28                   # px at 1080p-high surface; scaled by ``scale`` when auto_scale is on
    weight: int = 600                # 100..900
    line_spacing: float = 1.55       # line height as a multiple of the font size (Persian needs ~1.5)
    align: str = "center"            # right | center | left
    text_color: str = "#ffffff"
    position: str = "cover"          # cover | below | above | fixed_bottom
    max_width_frac: float = 0.9      # of the region width (cover/below/above) or of the screen (fixed_bottom)
    padding: int = 10
    radius: int = 8
    bg_enabled: bool = False
    bg_color: str = "#000000"
    bg_opacity: float = 0.55
    outline_enabled: bool = True
    outline_color: str = "#000000"
    outline_width: float = 3.0
    outline_opacity: float = 1.0
    auto_scale: bool = True

    @classmethod
    def from_settings(cls, get) -> "SubtitleStyle":
        """``get`` is Settings.get; every value is validated/clamped so a hand-edited file cannot crash rendering."""
        d = cls()
        def num(key, default, lo, hi, cast=float):
            try:
                return max(lo, min(hi, cast(get(key, default))))
            except (TypeError, ValueError):
                return default
        def color(key, default):
            v = str(get(key, default))
            return v if len(v) in (4, 7, 9) and v.startswith("#") else default
        pos = str(get("style.position", d.position))
        return cls(
            font=str(get("style.font", d.font)) or d.font,
            size=num("style.size", d.size, 8, 200, int), weight=num("style.weight", d.weight, 100, 900, int),
            line_spacing=num("style.line_spacing", d.line_spacing, 0.8, 3.0),
            align=str(get("style.align", d.align)) if str(get("style.align", d.align)) in ("right", "center", "left") else d.align,
            text_color=color("style.text_color", d.text_color),
            position=pos if pos in ("cover", "below", "above", "fixed_bottom") else d.position,
            bg_enabled=bool(get("style.background.enabled", d.bg_enabled)),
            bg_color=color("style.background.color", d.bg_color),
            bg_opacity=num("style.background.opacity", d.bg_opacity, 0.0, 1.0),
            outline_enabled=bool(get("style.outline.enabled", d.outline_enabled)),
            outline_color=color("style.outline.color", d.outline_color),
            outline_width=num("style.outline.width", d.outline_width, 0.0, 12.0),
            outline_opacity=num("style.outline.opacity", d.outline_opacity, 0.0, 1.0),
            auto_scale=bool(get("style.auto_scale", d.auto_scale)),
        )
