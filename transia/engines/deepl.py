"""DeepL: keyless web endpoint (unofficial) and the official REST API (needs a key).

Every address and header lives in the constants at the top, so a changed endpoint is a one-line fix.

* ``DeepLFreeEngine`` (``deepl_free``): the JSON-RPC endpoint the DeepL apps/web page use. No key, no account. It is NOT a
  public API: DeepL can change or block it at any time, it is rate-limited per IP (HTTP 429 is common) and using it may be
  against DeepL's terms. Hence ``unofficial``. Requests are spaced out and a block puts the engine into a cool-down.
* ``DeepLApiEngine`` (``deepl_api``): ``/v2/translate`` with a key from DeepL (a free plan exists; keys ending in ``:fx`` use
  the free host automatically). The supported way.

Persian (``FA``) is listed as a source and target language by DeepL's own pages, but availability can differ per endpoint
and plan: when DeepL refuses the pair the engine raises ``UnsupportedLanguageError`` with a clear message instead of retrying.
"""
from __future__ import annotations

import random
import time

from .base import EngineContext, register
from .errors import AuthError, BadResponseError, EngineError, RateLimitError, UnsupportedLanguageError
from .webtranslate import CHROME_UA, FAST_TIMEOUT, Endpoint, _WebChain

JSONRPC_URL = "https://www2.deepl.com/jsonrpc"
API_FREE_URL = "https://api-free.deepl.com/v2/translate"
API_PRO_URL = "https://api.deepl.com/v2/translate"
WEB_HEADERS = {"Accept": "*/*", "Accept-Language": "en-US,en;q=0.9", "x-app-os-name": "iOS", "x-app-os-version": "16.3.0",
               "x-app-device": "iPhone13,2", "x-app-build": "353933", "x-app-version": "2.6", "Referer": "https://www.deepl.com/",
               "User-Agent": "DeepL-iOS/2.6.0 iOS 16.3.0 (iPhone13,2)"}

_DEEPL_CODES = {"zh": "ZH", "pt": "PT", "en": "EN", "nb": "NB"}


def deepl_code(code: str, *, target: bool) -> str:
    c = (code or "").strip()
    if not c or c.lower() == "auto":
        return "auto"
    return _DEEPL_CODES.get(c.lower(), c.upper())


def _language_problem(msg: str) -> bool:
    m = (msg or "").lower()
    return "language" in m or ("lang" in m and "unsupported" in m)


@register
class DeepLFreeEngine(_WebChain):
    id, label = "deepl_free", "DeepL (بدون کلید، غیررسمی)"
    HOST = "www2.deepl.com"
    auto_source = True
    max_batch = 6
    COOLDOWN_BASE, COOLDOWN_MAX = 30.0, 300.0         # the web endpoint blocks quickly: back off for longer than Google

    def __init__(self, http=None, max_concurrent: int = 1, min_interval_ms: float = 400, **kw):
        super().__init__(http, max_concurrent, min_interval_ms, **kw)

    def _make_endpoints(self) -> list[Endpoint]:
        return [Endpoint("jsonrpc", "مسیر وب", True, self._jsonrpc)]

    @staticmethod
    def build_body(texts: list[str], src: str, tgt: str, now_ms: int | None = None, rid: int | None = None) -> str:
        """The request text. The id/timestamp/spacing rules mimic the official clients (the endpoint rejects odd values)."""
        import json
        rid = rid if rid is not None else (random.randint(0, 99999) + 8300000) * 1000
        ts = int(now_ms if now_ms is not None else time.time() * 1000)
        n = sum(t.count("i") for t in texts)
        if n:
            ts = ts - ts % (n + 1) + (n + 1)
        body = {"jsonrpc": "2.0", "method": "LMT_handle_texts", "id": rid,
                "params": {"splitting": "newlines", "lang": {"source_lang_user_selected": src, "target_lang": tgt},
                           "texts": [{"text": t, "requestAlternatives": 0} for t in texts], "timestamp": ts}}
        s = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        quirk = '"method" : "' if (rid + 5) % 29 == 0 or (rid + 3) % 13 == 0 else '"method": "'
        return s.replace('"method":"', quirk, 1)

    def _jsonrpc(self, texts: list[str], ctx: EngineContext) -> list[str | None]:
        src, tgt = deepl_code(ctx.src_lang, target=False), deepl_code(ctx.tgt_lang, target=True)
        data = self.http.post_body(JSONRPC_URL, self.build_body(texts, src, tgt), WEB_HEADERS, timeout=FAST_TIMEOUT)
        if isinstance(data, dict) and data.get("error"):
            err = data["error"] if isinstance(data["error"], dict) else {"message": str(data["error"])}
            code, msg = err.get("code"), str(err.get("message", ""))
            if str(code).startswith("1042") or "too many" in msg.lower() or code in (429, -32000):
                raise RateLimitError(f"DeepL محدودیت نرخ درخواست ({code}).", retry_after=30.0)
            if _language_problem(msg):
                raise UnsupportedLanguageError(f"DeepL این جفت زبان ({src}→{tgt}) را از مسیر بدون کلید نمی‌پذیرد: {msg}")
            raise BadResponseError(f"DeepL خطا {code}: {msg}")
        try:
            items = data["result"]["texts"]
            return [(i.get("text") or "").strip() or None for i in items]
        except (TypeError, KeyError, AttributeError):
            raise BadResponseError("پاسخ DeepL قابل خواندن نبود.") from None

    def warm(self) -> None:
        self.http.warm("https://www2.deepl.com/")


@register
class DeepLApiEngine(_WebChain):
    id, label = "deepl_api", "DeepL (API رسمی)"
    HOST = "api.deepl.com"
    unofficial = False
    official = True
    auto_source = True
    max_batch = 20

    def __init__(self, key: str = "", http=None, max_concurrent: int = 2, min_interval_ms: float = 60, **kw):
        self.key = (key or "").strip()
        super().__init__(http, max_concurrent, min_interval_ms, **kw)

    @property
    def url(self) -> str:
        return API_FREE_URL if self.key.endswith(":fx") else API_PRO_URL

    def _make_endpoints(self) -> list[Endpoint]:
        return [Endpoint("api", "API رسمی", True, self._api)]

    def _api(self, texts: list[str], ctx: EngineContext) -> list[str | None]:
        if not self.key:
            raise AuthError("کلید API دیپل وارد نشده است.")
        body: dict = {"text": texts, "target_lang": deepl_code(ctx.tgt_lang, target=True), "preserve_formatting": True}
        src = deepl_code(ctx.src_lang, target=False)
        if src != "auto":
            body["source_lang"] = src
        try:
            data = self.http.post_json(self.url, body, {"Authorization": f"DeepL-Auth-Key {self.key}", "User-Agent": CHROME_UA}, timeout=FAST_TIMEOUT)
        except EngineError as exc:
            if type(exc) is EngineError and "(400)" in str(exc):          # plain 400: the pair/parameters were refused
                raise UnsupportedLanguageError(f"DeepL این جفت زبان یا درخواست را نپذیرفت (۴۰۰): {exc}") from None
            raise
        try:
            return [(t.get("text") or "").strip() or None for t in data["translations"]]
        except (TypeError, KeyError, AttributeError):
            raise BadResponseError("پاسخ DeepL قابل خواندن نبود.") from None

