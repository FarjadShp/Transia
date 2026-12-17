"""Build the configured translation engine from settings + stored secrets."""
from __future__ import annotations

from ..engines.base import TranslationEngine
from ..engines.deepl import DeepLApiEngine, DeepLFreeEngine
from ..engines.google import GoogleCloudEngine
from ..engines.microsoft import MicrosoftApiEngine, MicrosoftFreeEngine
from ..engines.webtranslate import GoogleFreeEngine, YandexFreeEngine
from ..engines.llm import GeminiEngine, LocalAIEngine, OpenAIEngine

ENGINE_LABELS = {"google_cloud": "Google Translate (API رسمی)", "google_free": "Google Translate (بدون کلید)", "yandex_free": "Yandex Translate (بدون کلید، غیررسمی)",
                 "deepl_free": DeepLFreeEngine.label, "deepl_api": DeepLApiEngine.label,
                 "microsoft_free": MicrosoftFreeEngine.label, "microsoft_api": MicrosoftApiEngine.label,
                 "gemini": "Gemini AI", "openai": "OpenAI", "local_ai": "هوش مصنوعی محلی"}
NEEDS_KEY = {"google_cloud", "deepl_api", "microsoft_api", "gemini", "openai"}
UNOFFICIAL = {"google_free", "yandex_free", "deepl_free", "microsoft_free"}


def build_engine(engine_id: str, settings, secrets, http=None) -> TranslationEngine | None:
    """None when the engine cannot be used yet (unknown id, or the unofficial one not opted in)."""
    cfg = settings.get(f"engines.{engine_id}", {}) or {}
    if engine_id == "google_cloud":
        return GoogleCloudEngine(secrets.get("google_cloud"), http=http)
    if engine_id == "google_free":
        return GoogleFreeEngine(http, int(cfg.get("max_concurrent", 2)), float(cfg.get("min_interval_ms", 60)),
                                cfg.get("chrome_key", "")) if cfg.get("enabled") else None
    if engine_id == "yandex_free":
        return YandexFreeEngine(http, int(cfg.get("max_concurrent", 2)), float(cfg.get("min_interval_ms", 60))) if cfg.get("enabled") else None
    if engine_id == "deepl_free":
        return DeepLFreeEngine(http, int(cfg.get("max_concurrent", 1)), float(cfg.get("min_interval_ms", 400))) if cfg.get("enabled") else None
    if engine_id == "microsoft_free":
        return MicrosoftFreeEngine(http, int(cfg.get("max_concurrent", 2)), float(cfg.get("min_interval_ms", 150))) if cfg.get("enabled") else None
    if engine_id == "deepl_api":
        return DeepLApiEngine(secrets.get("deepl_api"), http, int(cfg.get("max_concurrent", 2)), float(cfg.get("min_interval_ms", 60)))
    if engine_id == "microsoft_api":
        return MicrosoftApiEngine(secrets.get("microsoft_api"), cfg.get("region", ""), http, int(cfg.get("max_concurrent", 2)),
                                  float(cfg.get("min_interval_ms", 60)), cfg.get("endpoint", ""))
    if engine_id == "gemini":
        temp = float(cfg.get("temperature", 0.3)) if cfg.get("send_temperature") else None
        return GeminiEngine(secrets.get("gemini"), cfg.get("model") or "gemini-flash-latest", temp,
                            cfg.get("thinking", "auto"), dict(cfg.get("params") or {}), http=http)
    if engine_id == "openai":
        return OpenAIEngine(secrets.get("openai"), cfg.get("model", ""), dict(cfg.get("params") or {}),
                            cfg.get("base_url") or "https://api.openai.com/v1", http=http)
    if engine_id == "local_ai":
        return LocalAIEngine(cfg.get("base_url") or "http://localhost:11434/v1", cfg.get("model", ""),
                             secrets.get("local_ai"), dict(cfg.get("params") or {}), bool(cfg.get("json_mode", True)), http=http)
    return None
