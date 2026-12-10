"""Common vocabulary of the speech studio: voices, audio, errors and the engine interface.

Everything here is independent of the translation system: an engine only ever sees plain text.
"""
from __future__ import annotations

import io
import re
import struct
import wave
from dataclasses import dataclass, field
from typing import Callable

from ..engines.errors import AuthError, BadResponseError, Cancelled, EngineError, NetworkError, RateLimitError, ServerError  # noqa: F401

# characters that make no sound but confuse some engines (bidi marks); ZWNJ (U+200C) is KEPT: Persian needs it
_INVISIBLE = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff\x00-\x08\x0b\x0c\x0e-\x1f]")
MAX_CHARS = 1200


def clean_speech_text(text: str, limit: int = MAX_CHARS) -> str:
    t = _INVISIBLE.sub("", text or "")
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > limit:
        cut = max(t.rfind(". ", 0, limit), t.rfind("؟ ", 0, limit), t.rfind("! ", 0, limit), t.rfind("؛ ", 0, limit))
        t = t[:cut + 1] if cut > limit // 2 else t[:limit]
    return t


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    locale: str = ""            # e.g. "fa-IR"
    gender: str = ""            # "male" | "female" | "" (unknown: never guessed)

    @property
    def lang(self) -> str:
        return self.locale.replace("_", "-").split("-")[0].lower()


@dataclass
class VoiceList:
    voices: list[Voice]
    note: str = ""              # shown to the user (e.g. "list came from the built-in fallback")


@dataclass
class Audio:
    data: bytes
    ext: str                    # ".wav" | ".mp3"


@dataclass
class Status:
    ready: bool
    message: str = ""           # why not ready / what is needed


@dataclass
class SynthRequest:
    text: str
    voice: str
    lang: str = "fa"
    rate: int = 0               # percent, -50..+100 (0 = normal)
    style: str = ""
    cancelled: Callable[[], bool] = field(default=lambda: False)


class TtsEngine:
    """Interface of every speech engine. Subclasses must not import optional libraries at module level."""
    id = ""
    label = ""
    online = False
    needs_key = False
    supports_rate = True
    supports_style = False
    persian_note = ""           # honest remark about Persian support

    def __init__(self, ctx: "TtsContext"):
        self.ctx = ctx

    def status(self) -> Status:                        # cheap, NO network
        raise NotImplementedError

    def voices(self, lang: str = "fa") -> VoiceList:   # may use the network: call it off the GUI thread
        raise NotImplementedError

    def synth(self, req: SynthRequest) -> Audio:       # blocking: call it off the GUI thread
        raise NotImplementedError

    def cache_token(self) -> str:                      # anything besides voice/rate/style that changes the audio (model name ...)
        return ""

    def shutdown(self) -> None:                        # release processes/resources (called when the studio is switched off / app exits)
        return None

    def style_support(self) -> tuple[bool, str]:       # does the CURRENT model take a delivery instruction in its own field? (+ why not)
        return self.supports_style, ""


@dataclass
class TtsContext:
    secrets: object                 # SecretStore-like: .get(name)
    get_setting: Callable           # settings.get(dotted, default)
    models_dir: object              # pathlib.Path
    http: object = None             # optional injected HTTP object (tests)


def secret_name(engine_id: str) -> str:
    return f"tts_{engine_id}"


def pcm_to_wav(pcm: bytes, rate: int = 24000, channels: int = 1, width: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def wav_duration(data: bytes) -> float:
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except (wave.Error, EOFError, struct.error):
        return 0.0


def ensure_wav(data: bytes, mime: str = "") -> bytes:
    """Gemini may return a finished WAV or headerless 16-bit PCM (rate in the mime type, default 24 kHz)."""
    if data[:4] == b"RIFF":
        return data
    m = re.search(r"rate=(\d+)", mime or "")
    return pcm_to_wav(data, int(m.group(1)) if m else 24000)
