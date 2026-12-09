"""LLM engines: Gemini (official API), OpenAI, and Local AI (OpenAI-compatible)."""
from __future__ import annotations

import re

from ..core.batch_parse import build_payload, parse_batch_response, parse_single_response
from ..core.prompts import DEFAULT_STYLE_PROMPT, render_system_prompt
from .base import EngineContext, TranslationEngine, register
from .errors import AuthError, BadResponseError, EngineError, NetworkError

LANG_NAMES = {"en": "English", "fa": "Persian (Farsi)", "ja": "Japanese", "ko": "Korean", "zh": "Chinese",
              "ar": "Arabic", "tr": "Turkish", "ru": "Russian", "de": "German", "fr": "French",
              "es": "Spanish", "it": "Italian", "pt": "Portuguese"}


def _system(ctx: EngineContext) -> str:
    return render_system_prompt(
        ctx.style_prompt or DEFAULT_STYLE_PROMPT,
        source_language=LANG_NAMES.get(ctx.src_lang, ctx.src_lang),
        target_language=LANG_NAMES.get(ctx.tgt_lang, ctx.tgt_lang),
        game=ctx.game, glossary=ctx.glossary, context=ctx.context_lines)


_NON_TEXT_GEMINI = ("image", "tts", "live", "audio", "embed", "imagen", "veo", "aqa", "robotics", "computer-use")
_NON_CHAT_OPENAI = ("embedding", "whisper", "tts", "dall-e", "moderation", "transcribe", "image", "realtime", "audio", "sora",
                    "davinci", "babbage")


def sort_models(ids: list[str]) -> list[str]:
    """``*-latest`` aliases first, then the rest with the highest version numbers on top."""
    def key(m: str):
        nums = [int(x) for x in re.findall(r"\d+", m)]
        return (0 if m.endswith("-latest") else 1, [-n for n in nums] or [0], m)
    return sorted(dict.fromkeys(ids), key=key)


def _keep(ids: list[str], banned: tuple[str, ...]) -> list[str]:
    return [i for i in ids if i and not any(b in i.lower() for b in banned)]


class _LLMEngine(TranslationEngine):
    uses_prompt = True
    max_batch = 12

    WARM_URL = ""

    def warm(self) -> None:
        if self.WARM_URL:
            self.http.warm(self.WARM_URL)

    def _complete(self, system: str, user: str) -> str:   # pragma: no cover - overridden
        raise NotImplementedError

    def translate_batch(self, texts, ctx: EngineContext):
        raw = self._complete(_system(ctx), build_payload(texts))
        got = parse_batch_response(raw, len(texts))
        if not got and len(texts) == 1:                     # model ignored JSON for a single line
            single = parse_single_response(raw)
            return [single or None]
        return [got.get(i) for i in range(len(texts))]


@register
class GeminiEngine(_LLMEngine):
    """Gemini via ``generateContent``.

    Verified against the official docs:
      * key goes in the ``x-goog-api-key`` header, never in the URL;
      * Gemini 3.x models ignore (and future ones reject) ``temperature``/``top_p``/``top_k`` ->
        ``temperature`` is sent only if the user explicitly asks for it;
      * Gemini 3.x thinks by default (medium/high), which is slow for live subtitles ->
        ``thinkingConfig.thinkingLevel = "low"`` (supported by every current Flash/Flash-Lite;
        ``minimal`` is NOT supported by all of them). ``auto`` sends it only for gemini-3*/-latest
        models, since 2.x models use a different field and would reject it.
    If the API still complains about one of these fields, it is dropped and the call is retried once.
    """
    id, label = "gemini", "Gemini AI"
    WARM_URL = "https://generativelanguage.googleapis.com/"
    ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    SCHEMA = {"type": "OBJECT", "required": ["translations"], "properties": {"translations": {
        "type": "ARRAY", "items": {"type": "OBJECT", "required": ["id", "text"],
                                   "properties": {"id": {"type": "INTEGER"}, "text": {"type": "STRING"}}}}}}
    THINKING_LEVELS = ("minimal", "low", "medium", "high")

    def __init__(self, api_key: str = "", model: str = "gemini-flash-latest", temperature: float | None = None,
                 thinking: str = "auto", extra: dict | None = None, http=None):
        super().__init__(http)
        self.api_key, self.model, self.temperature = api_key, model, temperature
        self.thinking, self.extra = thinking, extra or {}
        self._dropped: set[str] = set()                    # fields this model/API refused

    @property
    def model_name(self) -> str:
        return self.model

    def list_models(self) -> list[str]:
        """models.list: every model that supports generateContent and produces text (paginated)."""
        if not self.api_key:
            raise AuthError("کلید API جمینای وارد نشده است.")
        out: list[str] = []
        token = ""
        for _ in range(10):                                           # pageSize 1000 => normally a single page
            url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000" + (f"&pageToken={token}" if token else "")
            data = self.http.get_json(url, {"x-goog-api-key": self.api_key}, timeout=(6.0, 15.0))
            try:
                for m in data.get("models", []):
                    if "generateContent" in (m.get("supportedGenerationMethods") or []):
                        out.append(str(m["name"]).removeprefix("models/"))
                token = data.get("nextPageToken") or ""
            except (AttributeError, KeyError, TypeError):
                raise BadResponseError("پاسخ فهرست مدل‌های جمینای قابل خواندن نبود.") from None
            if not token:
                break
        models = sort_models(_keep(out, _NON_TEXT_GEMINI))
        if not models:
            raise EngineError("سرور هیچ مدل متنی برنگرداند.")
        return models

    def thinking_level(self) -> str | None:
        if self.thinking in self.THINKING_LEVELS:
            return self.thinking
        if self.thinking == "auto":
            m = self.model.lower()
            return "low" if (m.startswith("gemini-3") or m.endswith("-latest")) else None
        return None                                        # "off": never send

    def _generation_config(self) -> dict:
        gen: dict = {"responseMimeType": "application/json", "responseSchema": self.SCHEMA}
        if self.temperature is not None and "temperature" not in self._dropped:
            gen["temperature"] = self.temperature
        lvl = self.thinking_level()
        if lvl and "thinking" not in self._dropped:
            gen["thinkingConfig"] = {"thinkingLevel": lvl}
        gen.update(self.extra)                             # user JSON wins over everything above
        return gen

    def _complete(self, system: str, user: str) -> str:
        if not self.api_key:
            raise AuthError("کلید API جمینای وارد نشده است.")
        url = self.ENDPOINT.format(model=self.model)
        headers = {"x-goog-api-key": self.api_key}
        for attempt in (0, 1):
            body = {"systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user}]}],
                    "generationConfig": self._generation_config()}
            try:
                data = self.http.post_json(url, body, headers)
                break
            except EngineError as exc:
                msg = str(exc).lower()
                culprit = "thinking" if "thinking" in msg else "temperature" if "temperature" in msg else None
                if attempt == 0 and culprit and culprit not in self._dropped and not isinstance(exc, AuthError):
                    self._dropped.add(culprit)             # refused by this model: remember and retry once
                    continue
                raise
        block = (data.get("promptFeedback") or {}).get("blockReason")
        if block:
            raise EngineError(f"جمینای درخواست را مسدود کرد: {block}")
        try:
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        except (KeyError, IndexError, TypeError):
            raise BadResponseError("جمینای پاسخ قابل استفاده‌ای برنگرداند.") from None


class _OpenAICompat(_LLMEngine):
    """Chat Completions protocol: OpenAI, Ollama, LM Studio, llama.cpp server, ..."""

    def __init__(self, base_url: str, api_key: str = "", model: str = "", params: dict | None = None,
                 json_mode: bool = True, http=None):
        super().__init__(http)
        self.base_url, self.api_key, self.model = base_url.rstrip("/"), api_key, model
        self.params, self.json_mode = params or {}, json_mode      # user-supplied pass-through params

    @property
    def model_name(self) -> str:
        return self.model

    def warm(self) -> None:
        self.http.warm(self.base_url + "/")

    BANNED_MODELS: tuple[str, ...] = _NON_CHAT_OPENAI

    def list_models(self) -> list[str]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        data = self.http.get_json(f"{self.base_url}/models", headers, timeout=(6.0, 15.0))
        try:
            ids = [str(m["id"]) for m in data["data"]]
        except (KeyError, TypeError):
            raise BadResponseError("پاسخ فهرست مدل‌ها ساختار OpenAI نداشت.") from None
        models = sort_models(_keep(ids, self.BANNED_MODELS))
        if not models:
            raise EngineError("سرور هیچ مدل گفتگویی برنگرداند.")
        return models

    def _complete(self, system: str, user: str) -> str:
        if not self.model:
            raise EngineError("نام مدل مشخص نشده است.")
        body = {"model": self.model, "messages": [{"role": "system", "content": system},
                                                  {"role": "user", "content": user}], **self.params}
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            data = self.http.post_json(f"{self.base_url}/chat/completions", body, headers)
        except EngineError as exc:
            # many local servers reject response_format: retry once without it
            if self.json_mode and not isinstance(exc, AuthError) and "response_format" in str(exc):
                body.pop("response_format")
                data = self.http.post_json(f"{self.base_url}/chat/completions", body, headers)
            else:
                raise
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise BadResponseError("پاسخ مدل ساختار OpenAI نداشت.") from None


@register
class OpenAIEngine(_OpenAICompat):
    id, label = "openai", "OpenAI"

    def __init__(self, api_key: str = "", model: str = "", params: dict | None = None,
                 base_url: str = "https://api.openai.com/v1", http=None):
        super().__init__(base_url, api_key, model, params, True, http)

    def _complete(self, system, user):
        if not self.api_key:
            raise AuthError("کلید API اوپن‌ای‌آی وارد نشده است.")
        return super()._complete(system, user)

    def list_models(self) -> list[str]:
        if not self.api_key:
            raise AuthError("کلید API اوپن‌ای‌آی وارد نشده است.")
        return super().list_models()


@register
class LocalAIEngine(_OpenAICompat):
    """Ollama (http://localhost:11434/v1), LM Studio (http://localhost:1234/v1), ... — no internet needed."""
    id, label, needs_network = "local_ai", "هوش مصنوعی محلی", False
    max_batch = 6
    BANNED_MODELS = ("embed",)                                            # embedding models cannot translate

    def list_models(self) -> list[str]:
        try:
            return super().list_models()                                  # Ollama, LM Studio, llama.cpp ...: GET /v1/models
        except AuthError:
            raise
        except EngineError as first:
            if isinstance(first, NetworkError):
                raise
            root = re.sub(r"/v1/?$", "", self.base_url)                    # older Ollama: native listing
            try:
                data = self.http.get_json(f"{root}/api/tags", {}, timeout=(6.0, 15.0))
                names = [str(m["name"]) for m in data["models"]]
            except (EngineError, KeyError, TypeError):
                raise first from None
            models = sort_models(_keep(names, self.BANNED_MODELS))
            if not models:
                raise EngineError("سرور محلی هیچ مدلی نصب‌شده نشان نداد.") from None
            return models

    def __init__(self, base_url: str = "http://localhost:11434/v1", model: str = "", api_key: str = "",
                 params: dict | None = None, json_mode: bool = True, http=None):
        super().__init__(base_url, api_key, model, params, json_mode, http)
