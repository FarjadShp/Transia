"""Registry of speech engines. Constructing an engine never imports its optional library."""
from __future__ import annotations

from ..base import TtsContext, TtsEngine
from .local import ESpeak, PiperTTS, WindowsSAPI
from .online import AzureSpeech, EdgeTTS, GeminiTTS, OpenAITTS

ENGINE_CLASSES: list[type[TtsEngine]] = [EdgeTTS, AzureSpeech, GeminiTTS, OpenAITTS, PiperTTS, WindowsSAPI, ESpeak]


def build_engines(ctx: TtsContext) -> dict[str, TtsEngine]:
    return {cls.id: cls(ctx) for cls in ENGINE_CLASSES}
