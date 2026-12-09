"""Google Translate.

* ``google_cloud``  — official Cloud Translation API v2 (needs an API key).
  This is the stable, supported path and the recommended one.
* the keyless engines (Google via the Chrome endpoint, Yandex) live in ``webtranslate.py``.
"""
from __future__ import annotations

import html

from .base import EngineContext, TranslationEngine, register
from .errors import AuthError, BadResponseError


@register
class GoogleCloudEngine(TranslationEngine):
    id, label, max_batch = "google_cloud", "Google Translate (API رسمی)", 50

    def warm(self) -> None:
        self.http.warm("https://translation.googleapis.com/")

    def __init__(self, api_key: str = "", http=None):
        super().__init__(http)
        self.api_key = api_key

    def translate_batch(self, texts, ctx: EngineContext):
        if not self.api_key:
            raise AuthError("کلید API گوگل وارد نشده است.")
        body = {"q": texts, "source": ctx.src_lang, "target": ctx.tgt_lang, "format": "text"}
        data = self.http.post_json("https://translation.googleapis.com/language/translate/v2",
                                   body, {"x-goog-api-key": self.api_key}, timeout=FAST_TIMEOUT)
        try:
            items = data["data"]["translations"]
        except (KeyError, TypeError):
            raise BadResponseError("ساختار پاسخ Google Translate غیرمنتظره بود.") from None
        if len(items) != len(texts):
            raise BadResponseError("تعداد ترجمه‌های برگشتی با ورودی برابر نبود.")
        return [html.unescape(i.get("translatedText", "")).strip() or None for i in items]

FAST_TIMEOUT = (4.0, 10.0)                       # fail fast: a hanging request is worse than an error for live subtitles
