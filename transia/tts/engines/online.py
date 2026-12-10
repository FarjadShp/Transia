"""Online engines: Microsoft Edge TTS, Azure Speech, Gemini TTS, OpenAI TTS.

Azure, Gemini and OpenAI are plain REST calls (no extra library). Edge TTS needs the optional ``edge-tts`` package.
"""
from __future__ import annotations

import base64
import importlib.util
import re
from xml.sax.saxutils import escape

from ..base import (Audio, AuthError, BadResponseError, Cancelled, EngineError, NetworkError, Status, SynthRequest, TtsEngine,
                    Voice, VoiceList, ensure_wav, secret_name)
from ..net import json_of, request

_PERSIAN_FALLBACK = [Voice("fa-IR-FaridNeural", "Farid (فرید)", "fa-IR", "male"), Voice("fa-IR-DilaraNeural", "Dilara (دلارا)", "fa-IR", "female")]


def _pct(rate: int) -> str:
    return f"{int(rate):+d}%"


def _gender(g: str) -> str:
    g = (g or "").lower()
    return "male" if g == "male" else "female" if g == "female" else ""


class EdgeTTS(TtsEngine):
    id, label, online, needs_key = "edge", "Microsoft Edge TTS", True, False
    persian_note = "صداهای فارسی Farid و Dilara؛ فهرست از خود سرویس خوانده می‌شود."

    def status(self) -> Status:
        if importlib.util.find_spec("edge_tts") is None:
            return Status(False, "کتابخانه‌ی edge-tts نصب نیست (pip install edge-tts).")
        return Status(True, "آماده — نیازمند اینترنت")

    def voices(self, lang: str = "fa") -> VoiceList:
        import asyncio

        import edge_tts
        try:
            raw = asyncio.run(asyncio.wait_for(edge_tts.list_voices(), 20))
        except Exception as exc:                                # network / service problems
            fb = [v for v in _PERSIAN_FALLBACK if v.lang == lang]
            return VoiceList(fb, f"فهرست از سرویس دریافت نشد ({type(exc).__name__}); صداهای شناخته‌شده نمایش داده می‌شود." if fb
                             else "فهرست صداها از سرویس دریافت نشد.")
        out = [Voice(v["ShortName"], v.get("FriendlyName", v["ShortName"]).replace("Microsoft ", ""), v.get("Locale", ""), _gender(v.get("Gender")))
               for v in raw if str(v.get("Locale", "")).lower().startswith(lang.lower())]
        return VoiceList(sorted(out, key=lambda v: v.id))

    def synth(self, req: SynthRequest) -> Audio:
        import asyncio

        import edge_tts
        voice = req.voice or "fa-IR-FaridNeural"

        async def run() -> bytes:
            buf = bytearray()
            comm = edge_tts.Communicate(req.text, voice, rate=_pct(req.rate))
            async for chunk in comm.stream():
                if req.cancelled():
                    raise Cancelled("cancelled")
                if chunk.get("type") == "audio":
                    buf += chunk["data"]
            return bytes(buf)
        try:
            data = asyncio.run(asyncio.wait_for(run(), 30))
        except Cancelled:
            raise
        except asyncio.TimeoutError:
            raise NetworkError("مهلت پاسخ‌گویی Edge TTS تمام شد.") from None
        except Exception as exc:
            name = type(exc).__name__
            if name in ("NoAudioReceived", "ConnectionClosedBeforeAudio", "IncompleteAudio"):
                raise EngineError("سرویس Edge TTS صدایی برنگرداند. صدا یا متن را بررسی کنید.") from None
            if name in ("WebSocketError", "UnexpectedResponse", "SkewAdjustmentError"):
                raise EngineError(f"سرویس Edge TTS درخواست را نپذیرفت ({name}). شاید لازم باشد edge-tts را به‌روز کنید.") from None
            raise NetworkError(f"اتصال به Edge TTS برقرار نشد ({name}).") from None
        if not data:
            raise EngineError("سرویس Edge TTS صدایی برنگرداند.")
        return Audio(data, ".mp3")


class AzureSpeech(TtsEngine):
    id, label, online, needs_key = "azure", "Microsoft Azure Speech", True, True
    persian_note = "صداهای fa-IR (Farid و Dilara)؛ نیازمند کلید و منطقه‌ی سرویس Speech در Azure."
    _REGION = re.compile(r"^[a-z0-9]{3,30}$")

    def _region(self) -> str:
        r = str(self.ctx.get_setting("tts.azure_region", "") or "").strip().lower()
        return r if self._REGION.match(r) else ""

    def status(self) -> Status:
        if not self.ctx.secrets.get(secret_name(self.id)):
            return Status(False, "کلید API سرویس Azure Speech وارد نشده است.")
        if not self._region():
            return Status(False, "منطقه‌ی سرویس (مثلاً westeurope یا eastus) وارد نشده یا نامعتبر است.")
        return Status(True, "آماده — نیازمند اینترنت")

    def _h(self) -> dict:
        return {"Ocp-Apim-Subscription-Key": self.ctx.secrets.get(secret_name(self.id))}

    def voices(self, lang: str = "fa") -> VoiceList:
        st = self.status()
        if not st.ready:
            return VoiceList([v for v in _PERSIAN_FALLBACK if v.lang == lang], "فهرست واقعی پس از وارد کردن کلید و منطقه دریافت می‌شود.")
        resp = request("GET", f"https://{self._region()}.tts.speech.microsoft.com/cognitiveservices/voices/list", headers=self._h())
        out = [Voice(v["ShortName"], v.get("LocalName") or v["ShortName"], v.get("Locale", ""), _gender(v.get("Gender")))
               for v in json_of(resp) if isinstance(v, dict) and str(v.get("Locale", "")).lower().startswith(lang.lower())]
        return VoiceList(sorted(out, key=lambda v: v.id))

    def synth(self, req: SynthRequest) -> Audio:
        voice = req.voice or "fa-IR-FaridNeural"
        locale = "-".join(voice.split("-")[:2]) if voice.count("-") >= 2 else "fa-IR"
        ssml = (f"<speak version='1.0' xml:lang='{escape(locale)}' xmlns='http://www.w3.org/2001/10/synthesis'>"
                f"<voice name='{escape(voice, {chr(39): '&apos;'})}'><prosody rate='{_pct(req.rate)}'>{escape(req.text)}</prosody></voice></speak>")
        resp = request("POST", f"https://{self._region()}.tts.speech.microsoft.com/cognitiveservices/v1",
                       headers={**self._h(), "Content-Type": "application/ssml+xml", "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm"},
                       data=ssml.encode("utf-8"))
        if not resp.content:
            raise BadResponseError("Azure صدایی برنگرداند.")
        return Audio(resp.content, ".wav")

    def cache_token(self) -> str:
        return self._region()


GEMINI_VOICES = {  # prebuilt voice -> gender (Google's voice table)
    "Achernar": "female", "Achird": "male", "Algenib": "male", "Algieba": "male", "Alnilam": "male", "Aoede": "female",
    "Autonoe": "female", "Callirrhoe": "female", "Charon": "male", "Despina": "female", "Enceladus": "male", "Erinome": "female",
    "Fenrir": "male", "Gacrux": "female", "Iapetus": "male", "Kore": "female", "Laomedeia": "female", "Leda": "female",
    "Orus": "male", "Puck": "male", "Pulcherrima": "female", "Rasalgethi": "male", "Sadachbia": "male", "Sadaltager": "male",
    "Schedar": "male", "Sulafat": "female", "Umbriel": "male", "Vindemiatrix": "female", "Zephyr": "female", "Zubenelgenubi": "male"}
GEMINI_MODELS = ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts"]


def gemini_uses_speech_metadata(model: str) -> bool:
    """Gemini 3.8+ TTS: text is a verbatim transcript and delivery goes in ``parts[].speechMetadata.style``.
    Older models (3.1 preview, 2.5) have no such field (their style lived inside the prompt text, which we never do)."""
    m = re.match(r"^gemini-(\d+)\.(\d+)", model or "")
    return True if not m else (int(m.group(1)), int(m.group(2))) >= (3, 8)


class GeminiTTS(TtsEngine):
    id, label, online, needs_key = "gemini", "Google Gemini TTS", True, True
    supports_rate, supports_style = False, True
    persian_note = "فارسی (fa-IR) در مستندات Google «پیش‌نمایشی» است؛ کیفیت را با دکمه‌ی آزمایش صدا بسنجید. سرعت قابل تنظیم نیست؛ سبک بیان (در مدل‌های ۳٫۸ به بعد) در فیلد جداگانه ارسال می‌شود."
    _MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{2,79}$")

    def _model(self) -> str:
        m = str(self.ctx.get_setting("tts.gemini_model", "") or "").strip() or GEMINI_MODELS[0]
        return m if self._MODEL.match(m) else GEMINI_MODELS[0]

    def style_support(self) -> tuple[bool, str]:
        if gemini_uses_speech_metadata(self._model()):
            return True, ""
        return False, "این مدل قدیمی فیلد جداگانه‌ای برای سبک بیان ندارد؛ دستور لحن ارسال نمی‌شود (برای لحن، مدل ۳٫۸ یا جدیدتر را انتخاب کنید)."

    def status(self) -> Status:
        return Status(True, "آماده — نیازمند اینترنت") if self.ctx.secrets.get(secret_name(self.id)) else Status(False, "کلید API Gemini وارد نشده است.")

    def voices(self, lang: str = "fa") -> VoiceList:
        return VoiceList([Voice(n, n, "", g) for n, g in sorted(GEMINI_VOICES.items())], "صداهای آماده‌ی Gemini؛ زبان از روی متن تشخیص داده می‌شود.")

    def build_body(self, req: SynthRequest) -> dict:
        """Request body. ``req.text`` is ONLY the transcript; the style (when supported) is its own field."""
        voice = req.voice or "Kore"
        if gemini_uses_speech_metadata(self._model()):
            part: dict = {"text": req.text}
            if req.style.strip():
                part["speechMetadata"] = {"style": req.style.strip()}
            speech = {"voiceConfig": {"voice": voice}}
        else:                                           # legacy schema: no style field exists -> style is not sent at all
            part = {"text": req.text}
            speech = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}
        return {"contents": [{"parts": [part]}], "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": speech}}

    def synth(self, req: SynthRequest) -> Audio:
        resp = request("POST", f"https://generativelanguage.googleapis.com/v1beta/models/{self._model()}:generateContent",
                       headers={"x-goog-api-key": self.ctx.secrets.get(secret_name(self.id))}, json_body=self.build_body(req))
        data = json_of(resp)
        try:
            part = next(p for p in data["candidates"][0]["content"]["parts"] if "inlineData" in p)["inlineData"]
            raw = base64.b64decode(part["data"])
        except (KeyError, IndexError, StopIteration, TypeError, ValueError):
            raise BadResponseError("Gemini صدایی برنگرداند (ممکن است مدل یا زبان پشتیبانی نشود).") from None
        return Audio(ensure_wav(raw, part.get("mimeType", "")), ".wav")

    def cache_token(self) -> str:
        return self._model()


OPENAI_MODELS = ["gpt-4o-mini-tts", "tts-1", "tts-1-hd"]
OPENAI_VOICES = ["alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse", "marin", "cedar"]


def openai_instructions_support(model: str) -> str:
    """"yes" | "no" | "unknown". Per OpenAI's speech docs ``instructions`` works with gpt-4o-mini-tts and NOT with tts-1 / tts-1-hd."""
    m = (model or "").lower()
    if m.startswith("tts-"):
        return "no"
    if m.startswith("gpt-4o-mini-tts"):
        return "yes"
    return "unknown"


class OpenAITTS(TtsEngine):
    id, label, online, needs_key = "openai", "OpenAI TTS", True, True
    supports_style = True
    persian_note = "فارسی رسمی پشتیبانی می‌شود ولی کیفیت متغیر است؛ آزمایش کنید. سبک بیان (instructions) فقط در مدل gpt-4o-mini-tts اثر دارد و جدا از متن ارسال می‌شود."
    _MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{2,79}$")

    def _model(self) -> str:
        m = str(self.ctx.get_setting("tts.openai_model", "") or "").strip() or OPENAI_MODELS[0]
        return m if self._MODEL.match(m) else OPENAI_MODELS[0]

    def style_support(self) -> tuple[bool, str]:
        sup = openai_instructions_support(self._model())
        if sup == "no":
            return False, "مدل‌های tts-1 و tts-1-hd پارامتر instructions را پشتیبانی نمی‌کنند؛ دستور لحن ارسال نمی‌شود (gpt-4o-mini-tts را انتخاب کنید)."
        if sup == "unknown":
            return True, "پشتیبانی این مدل از instructions در مستندات تأیید نشده؛ دستور لحن ارسال می‌شود و اگر مدل نپذیرد خطا می‌بینید."
        return True, ""

    def status(self) -> Status:
        return Status(True, "آماده — نیازمند اینترنت") if self.ctx.secrets.get(secret_name(self.id)) else Status(False, "کلید API OpenAI وارد نشده است.")

    def voices(self, lang: str = "fa") -> VoiceList:
        return VoiceList([Voice(v, v, "", "") for v in OPENAI_VOICES], "صداهای آماده‌ی OpenAI؛ زبان از روی متن تشخیص داده می‌شود.")

    def build_body(self, req: SynthRequest) -> dict:
        """``input`` = the transcript only; ``instructions`` = the style only (and only for models that support it)."""
        body = {"model": self._model(), "voice": req.voice or "alloy", "input": req.text, "response_format": "wav",
                "speed": max(0.25, min(4.0, 1 + req.rate / 100))}
        if req.style.strip() and openai_instructions_support(self._model()) != "no":
            body["instructions"] = req.style.strip()
        return body

    def synth(self, req: SynthRequest) -> Audio:
        resp = request("POST", "https://api.openai.com/v1/audio/speech",
                       headers={"Authorization": f"Bearer {self.ctx.secrets.get(secret_name(self.id))}"}, json_body=self.build_body(req))
        if not resp.content:
            raise BadResponseError("OpenAI صدایی برنگرداند.")
        return Audio(resp.content, ".wav")

    def cache_token(self) -> str:
        return self._model()
