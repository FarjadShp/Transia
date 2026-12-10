"""Updatable list of Gemini / OpenAI speech models, so a new TTS model can be used without a new Transia release.

Sources (official APIs, called with the user's own stored key, only when the user presses the button):
  * Gemini : GET https://generativelanguage.googleapis.com/v1beta/models  (name, displayName, description, supportedGenerationMethods)
  * OpenAI : GET https://api.openai.com/v1/models                          (id, created - nothing else)

Neither API has a "supports speech" field, so a model is listed only if the SERVER returned it AND it passes a documented
rule: Gemini - supports ``generateContent`` and its id carries the ``tts`` token (the naming of Google's speech models);
OpenAI - id is ``tts-<n>...`` or contains the ``tts`` token (``gpt-4o-mini-tts``). Such a model is shown as
"new, unverified" until the user checks it with the sound test; it is never selected automatically.
Everything coming from a server is DATA: ids are validated with a strict pattern, texts are shortened and stripped of
control characters, and nothing from them is ever executed or used to build a command.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .base import EngineError, secret_name
from . import net

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models"
OPENAI_URL = "https://api.openai.com/v1/models"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{2,79}$")
_TTS_TOKEN = re.compile(r"(^|[-_.])tts($|[-_.])")
_CTRL = re.compile(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")

# built-in baseline: what this Transia version was written against (documented facts only)
BASELINE: dict[str, list[tuple[str, str]]] = {
    "gemini": [("gemini-3.8-flash-tts", "نسل ۳٫۸ خانواده‌ی Flash؛ توضیح کامل‌تر پس از به‌روزرسانی فهرست از سرور"),
               ("gemini-3.8-flash-lite-tts", "نسخه‌ی سبک‌تر نسل ۳٫۸؛ توضیح کامل‌تر پس از به‌روزرسانی فهرست از سرور"),
               ("gemini-3.1-flash-tts-preview", "نسخه‌ی پیش‌نمایشی نسل ۳٫۱"),
               ("gemini-2.5-flash-preview-tts", "نسل ۲٫۵ (قدیمی‌تر)، پیش‌نمایشی")],
    "openai": [("gpt-4o-mini-tts", "پشتیبانی از instructions برای کنترل سبک بیان"),
               ("tts-1", "مدل سریع؛ بدون instructions"),
               ("tts-1-hd", "کیفیت بالاتر با تأخیر بیشتر؛ بدون instructions")],
}
STATUS_TEXT = {
    "supported": "معتبر — هم در فهرست سرور است و هم در فهرست برنامه",
    "new": "جدید — سرور آن را برگرداند، ولی هنوز تأیید نشده؛ با «آزمایش صدا» بسنجید",
    "builtin": "فهرست داخلی برنامه — هنوز با سرور تطبیق داده نشده",
    "gone": "در آخرین فهرست سرور نیست — احتمالاً منسوخ، غیرفعال یا برای کلید شما در دسترس نیست (حذف نشده است)",
}
_ORDER = {"supported": 0, "new": 1, "builtin": 2, "gone": 3}


@dataclass
class ModelEntry:
    id: str
    status: str                  # supported | new | builtin | gone
    display: str = ""
    description: str = ""
    preview: bool = False

    @property
    def status_text(self) -> str:
        return STATUS_TEXT[self.status] + (" (پیش‌نمایشی)" if self.preview else "")


@dataclass
class RefreshResult:
    ok: bool
    error: str = ""
    found: int = 0
    added: list[str] | None = None
    note: str = ""


def _text(v, n=300) -> str:
    return _CTRL.sub("", str(v or "")).strip()[:n]


def is_gemini_speech(model: dict) -> str | None:
    """Model id when this entry looks like a speech model, else None."""
    mid = str(model.get("name", "")).removeprefix("models/")
    methods = model.get("supportedGenerationMethods") or []
    if not _ID.match(mid) or "generateContent" not in methods:
        return None
    if _TTS_TOKEN.search(mid.lower()) and "native-audio" not in mid and "live" not in mid:
        return mid
    return None


def is_openai_speech(model: dict) -> str | None:
    mid = str(model.get("id", ""))
    if not _ID.match(mid):
        return None
    low = mid.lower()
    return mid if (re.match(r"^tts-\d", low) or _TTS_TOKEN.search(low)) else None


class ModelCatalog:
    """Persistent merge of baseline + everything ever returned by the servers. Old models are never deleted."""

    def __init__(self, path: str | Path, request=None):
        self.path = Path(path)
        self._request = request or net.request
        self._lock = threading.Lock()

    # ---- storage ----------------------------------------------------------------------------------------------------------
    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def last_updated(self, engine: str) -> float | None:
        v = self._load().get(engine, {}).get("fetched")
        return float(v) if isinstance(v, (int, float)) else None

    # ---- view -----------------------------------------------------------------------------------------------------------------
    def entries(self, engine: str) -> list[ModelEntry]:
        rec = self._load().get(engine, {})
        stored = rec.get("models", {}) if isinstance(rec.get("models"), dict) else {}
        latest = set(rec.get("latest", [])) if rec.get("fetched") else None
        base = {mid: desc for mid, desc in BASELINE.get(engine, [])}
        out: dict[str, ModelEntry] = {}
        for mid, desc in base.items():
            out[mid] = ModelEntry(mid, "builtin", "", desc)
        for mid, m in stored.items():
            if not _ID.match(str(mid)):
                continue
            e = out.setdefault(mid, ModelEntry(mid, "builtin"))
            e.display = _text(m.get("display"), 80)
            e.description = _text(m.get("description")) or e.description
        for e in out.values():
            if latest is not None:
                e.status = ("supported" if e.id in base else "new") if e.id in latest else "gone"
            e.preview = "preview" in e.id.lower()
        return sorted(out.values(), key=lambda e: (_ORDER[e.status], base_order(engine, e.id), e.id))

    def get(self, engine: str, model_id: str) -> ModelEntry | None:
        return next((e for e in self.entries(engine) if e.id == model_id), None)

    # ---- refresh (blocking: call from a worker thread) ----------------------------------------------------------------------------------
    def refresh(self, engine: str, api_key: str) -> RefreshResult:
        if engine not in ("gemini", "openai"):
            return RefreshResult(False, "این موتور فهرست مدل از سرور ندارد.")
        if not api_key:
            return RefreshResult(False, "ابتدا کلید API همین موتور را وارد کنید.")
        try:
            found = self._fetch_gemini(api_key) if engine == "gemini" else self._fetch_openai(api_key)
        except EngineError as exc:                                  # network, key, quota, server: the previous list stays untouched
            return RefreshResult(False, str(exc))
        except Exception as exc:
            return RefreshResult(False, f"دریافت فهرست ناموفق بود ({type(exc).__name__}). فهرست قبلی حفظ شد.")
        with self._lock:
            data = self._load()
            rec = data.setdefault(engine, {})
            models = rec.setdefault("models", {})
            before = set(models) | {m for m, _ in BASELINE.get(engine, [])}
            now = time.time()
            for mid, info in found.items():
                m = models.setdefault(mid, {"first_seen": now})
                m.update(display=info.get("display", ""), description=info.get("description", ""), last_seen=now)
            rec["latest"] = sorted(found)
            rec["fetched"] = now
            self._save(data)
        added = sorted(set(found) - before)
        note = "" if found else "سرور مدل گفتاری برنگرداند؛ فهرست داخلی حفظ شد."
        return RefreshResult(True, "", len(found), added, note)

    def _fetch_gemini(self, key: str) -> dict[str, dict]:
        out: dict[str, dict] = {}
        token = ""
        for _ in range(8):                                          # pages; the list is a few dozen models
            url = f"{GEMINI_URL}?pageSize=1000" + (f"&pageToken={token}" if token else "")
            data = net.json_of(self._request("GET", url, headers={"x-goog-api-key": key}))
            data = data if isinstance(data, dict) else {}
            for m in data.get("models", []) if isinstance(data.get("models"), list) else []:
                if isinstance(m, dict) and (mid := is_gemini_speech(m)):
                    out[mid] = {"display": _text(m.get("displayName"), 80), "description": _text(m.get("description"))}
            token = _text(data.get("nextPageToken"), 200)
            if not token or not re.match(r"^[A-Za-z0-9_\-=+/.]+$", token):
                break
        return out

    def _fetch_openai(self, key: str) -> dict[str, dict]:
        data = net.json_of(self._request("GET", OPENAI_URL, headers={"Authorization": f"Bearer {key}"}))
        items = data.get("data", []) if isinstance(data, dict) else []
        out: dict[str, dict] = {}
        for m in items if isinstance(items, list) else []:
            if isinstance(m, dict) and (mid := is_openai_speech(m)):
                out[mid] = {"display": "", "description": ""}
        return out


def base_order(engine: str, mid: str) -> int:
    ids = [m for m, _ in BASELINE.get(engine, [])]
    return ids.index(mid) if mid in ids else len(ids)


def key_for(secrets, engine: str) -> str:
    return secrets.get(secret_name(engine)) or ""
