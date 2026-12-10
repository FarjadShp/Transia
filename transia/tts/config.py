"""Speech studio settings, stored INSIDE the existing profile system (``profile_data[<profile>]['tts']``).

* nothing is written until the user changes something; a profile without TTS data gets the safe defaults below
  (studio off, auto-read off, subtitles untouched);
* API keys are never part of this data: they live in the SecretStore, once per engine, and a profile switch
  neither copies nor reveals them;
* connection details that are not per-game (Azure region, model names, cache size) are global settings ``tts.*``.
"""
from __future__ import annotations

import copy

QUEUE_MODES = {"replace": "ترجمه‌ی جدید، صدای قبلی را قطع کند", "queue": "به صف اضافه شود و به‌ترتیب خوانده شود",
               "skip_busy": "تا پایان صدای فعلی، ترجمه‌های جدید خوانده نشوند"}

PROFILE_DEFAULTS: dict = {
    "enabled": False,            # the studio itself
    "auto_read": False,          # read every new translation (independent of "enabled")
    "read_only": False,          # hide the subtitle (independent of auto_read)
    "engine": "",                # "" = none chosen yet
    "volume": 100,               # 0..100
    "queue_mode": "replace",
    "pause_ms": 250,             # gap between two queued dialogues
    "skip_duplicates": True,
    "dedupe_s": 10,              # same text again within N seconds is not read again
    "include_speaker": False,
    "engines": {},               # engine id -> {"voice": str, "rate": int, "style": str}
}
ENGINE_DEFAULTS: dict = {"voice": "", "rate": 0, "style": ""}
GLOBAL_DEFAULTS: dict = {"azure_region": "", "gemini_model": "gemini-3.8-flash-tts", "openai_model": "gpt-4o-mini-tts",
                         "cache_enabled": True, "cache_mb": 64}


def _clamp(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def normalize(raw: dict | None) -> dict:
    """Stored (possibly partial / damaged) data -> complete, validated config."""
    raw = raw if isinstance(raw, dict) else {}
    cfg = copy.deepcopy(PROFILE_DEFAULTS)
    for k in ("enabled", "auto_read", "read_only", "skip_duplicates", "include_speaker"):
        if k in raw:
            cfg[k] = bool(raw[k])
    if isinstance(raw.get("engine"), str):
        cfg["engine"] = raw["engine"]
    if raw.get("queue_mode") in QUEUE_MODES:
        cfg["queue_mode"] = raw["queue_mode"]
    cfg["volume"] = _clamp(raw.get("volume", cfg["volume"]), 0, 100, 100)
    cfg["pause_ms"] = _clamp(raw.get("pause_ms", cfg["pause_ms"]), 0, 5000, 250)
    cfg["dedupe_s"] = _clamp(raw.get("dedupe_s", cfg["dedupe_s"]), 0, 120, 10)
    engines = raw.get("engines") if isinstance(raw.get("engines"), dict) else {}
    for eid, e in engines.items():
        e = e if isinstance(e, dict) else {}
        cfg["engines"][str(eid)] = {"voice": str(e.get("voice", "") or ""), "rate": _clamp(e.get("rate", 0), -50, 100, 0),
                                    "style": str(e.get("style", "") or "")[:200]}
    return cfg


class TtsConfig:
    """Reads/writes the speech config of a profile through the existing ProfileManager (no second storage)."""

    def __init__(self, profiles, settings):
        self.profiles, self.settings = profiles, settings

    def get(self, name: str | None = None) -> dict:
        return normalize(self.profiles.data(name).get("tts"))

    def set(self, key: str, value, name: str | None = None) -> None:
        cur = copy.deepcopy(self.profiles.data(name).get("tts")) if isinstance(self.profiles.data(name).get("tts"), dict) else {}
        cur[key] = value
        self.profiles.set_data("tts", cur, name)

    def engine(self, eid: str, name: str | None = None) -> dict:
        return {**ENGINE_DEFAULTS, **self.get(name)["engines"].get(eid, {})}

    def set_engine(self, eid: str, key: str, value, name: str | None = None) -> None:
        stored = self.profiles.data(name).get("tts")
        cur = copy.deepcopy(stored) if isinstance(stored, dict) else {}
        engines = cur.setdefault("engines", {})
        engines.setdefault(eid, {})[key] = value
        self.profiles.set_data("tts", cur, name)

    # ---- global (not per profile) ---------------------------------------------------------------
    def g(self, key: str):
        return self.settings.get(f"tts.{key}", GLOBAL_DEFAULTS[key])

    def set_g(self, key: str, value) -> None:
        self.settings.set(f"tts.{key}", value)
