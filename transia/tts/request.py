"""The one place where the SPOKEN TEXT and the DELIVERY INSTRUCTION are separated.

Rule of the whole speech studio: the translation is the transcript and nothing else; the style/tone instruction only
ever travels in the engine's own, official style field - never inside the text. Engines receive both values already
separated (``SynthRequest.text`` / ``SynthRequest.style``) and may only put ``text`` into the text field and ``style``
into the style field. If the selected model has no such field the instruction is DROPPED (and the UI says so);
it is never merged into the text.
"""
from __future__ import annotations

import re

from .base import clean_speech_text

_CTRL = re.compile(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")
MAX_STYLE = 200


def clean_style(style: str | None) -> str:
    return " ".join(_CTRL.sub(" ", style or "").split())[:MAX_STYLE]


def prepare_inputs(text: str, style: str | None, engine) -> tuple[str, str]:
    """-> (text to speak, style to apply). ``style`` is "" when empty or when the current model has no style field."""
    spoken = clean_speech_text(text)
    ok, _why = engine.style_support()
    st = clean_style(style) if ok else ""
    return spoken, st
