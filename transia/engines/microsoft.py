"""Microsoft Translator: keyless Edge endpoint (unofficial) and the official Azure Translator API (needs a key).

All addresses are constants at the top (one-line fix if they change).

* ``MicrosoftFreeEngine`` (``microsoft_free``): the Translator service Microsoft Edge uses for page translation. A short-lived
  token is fetched from ``edge.microsoft.com/translate/auth`` (no account, no key) and sent as a Bearer token to
  ``api-edge.cognitive.microsofttranslator.com``. NOT a public API: it can change or be blocked, it has no guaranteed quota,
  and Microsoft's terms for it are not those of the paid service. Hence ``unofficial``.
* ``MicrosoftApiEngine`` (``microsoft_api``): Azure AI Translator v3 with a subscription key (+ region for regional resources).

Persian is code ``fa`` (supported as source AND target by Microsoft Translator); source ``auto`` omits ``from`` so the service detects it.
"""
from __future__ import annotations

import base64
import json
import threading
import time

from .base import EngineContext, register
from .errors import AuthError, BadResponseError, NetworkError, RateLimitError, ServerError
from .webtranslate import CHROME_UA, FAST_TIMEOUT, Endpoint, _WebChain

EDGE_AUTH_URL = "https://edge.microsoft.com/translate/auth"
EDGE_TRANSLATE_URL = "https://api-edge.cognitive.microsofttranslator.com/translate"
AZURE_TRANSLATE_URL = "https://api.cognitive.microsofttranslator.com/translate"
API_VERSION = "3.0"

_MS_CODES = {"zh": "zh-Hans", "auto": ""}


def ms_code(code: str) -> str:
    c = (code or "").strip()
    return _MS_CODES.get(c.lower(), c)


def _parse(data, n: int) -> list[str | None]:
    try:
        if not isinstance(data, list) or len(data) != n:
            raise TypeError
        return [(item["translations"][0]["text"] or "").strip() or None for item in data]
    except (TypeError, KeyError, IndexError):
        raise BadResponseError("پاسخ Microsoft Translator قابل خواندن نبود.") from None


def _jwt_expiry(token: str, default_ttl: float = 540.0, now=time.time) -> float:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])
    except Exception:
        return now() + default_ttl


class _TokenCache:
    """One token shared by all engine instances (it is valid for ~10 minutes)."""

    def __init__(self, now=time.time):
        self.now, self.token, self.expires, self.lock = now, "", 0.0, threading.Lock()

    def get(self, fetch) -> str:
        with self.lock:
            if self.token and self.now() < self.expires - 60:
                return self.token
            tok = fetch()
            if not tok or len(tok) < 20 or " " in tok:
                raise BadResponseError("توکن Microsoft Translator معتبر نبود.")
            self.token, self.expires = tok, _jwt_expiry(tok, now=self.now)
            return tok

    def clear(self) -> None:
        with self.lock:
            self.token, self.expires = "", 0.0


_TOKENS = _TokenCache()


@register
class MicrosoftFreeEngine(_WebChain):
    id, label = "microsoft_free", "Microsoft Translator (بدون کلید، غیررسمی)"
    HOST = "api-edge.cognitive.microsofttranslator.com"
    auto_source = True
    max_batch = 10
    COOLDOWN_BASE, COOLDOWN_MAX = 20.0, 240.0

    def __init__(self, http=None, max_concurrent: int = 2, min_interval_ms: float = 150, tokens: _TokenCache | None = None, **kw):
        self.tokens = tokens or _TOKENS
        super().__init__(http, max_concurrent, min_interval_ms, **kw)

    def _make_endpoints(self) -> list[Endpoint]:
        return [Endpoint("edge", "مسیر Edge", True, self._edge)]

    def _fetch_token(self) -> str:
        try:
            return self.http.get_text(EDGE_AUTH_URL, {"User-Agent": CHROME_UA}, timeout=FAST_TIMEOUT)
        except AuthError as exc:                      # 401/403 on the keyless token page = blocked, not "wrong key"
            raise RateLimitError(f"دریافت توکن Microsoft رد شد: {exc}", retry_after=60.0) from None

    def _edge(self, texts: list[str], ctx: EngineContext) -> list[str | None]:
        params = {"api-version": API_VERSION, "to": ms_code(ctx.tgt_lang), "includeSentenceLength": "false"}
        if ms_code(ctx.src_lang):
            params["from"] = ms_code(ctx.src_lang)
        body = [{"Text": t} for t in texts]
        for attempt in (0, 1):
            token = self.tokens.get(self._fetch_token)
            try:
                data = self.http.post_json(EDGE_TRANSLATE_URL, body, {"Authorization": f"Bearer {token}", "User-Agent": CHROME_UA},
                                           timeout=FAST_TIMEOUT, params=params)
                return _parse(data, len(texts))
            except AuthError as exc:                  # token expired early: get a new one once
                self.tokens.clear()
                if attempt == 1:
                    raise RateLimitError(f"Microsoft درخواست را نپذیرفت: {exc}", retry_after=60.0) from None
        raise AssertionError("unreachable")           # pragma: no cover

    def warm(self) -> None:
        self.http.warm("https://api-edge.cognitive.microsofttranslator.com/")


@register
class MicrosoftApiEngine(_WebChain):
    id, label = "microsoft_api", "Microsoft Translator (API رسمی Azure)"
    HOST = "api.cognitive.microsofttranslator.com"
    unofficial = False
    official = True
    auto_source = True
    max_batch = 20

    def __init__(self, key: str = "", region: str = "", http=None, max_concurrent: int = 2, min_interval_ms: float = 60,
                 endpoint: str = "", **kw):
        self.key, self.region = (key or "").strip(), (region or "").strip()
        self.url = (endpoint or "").strip().rstrip("/") or AZURE_TRANSLATE_URL
        if self.url != AZURE_TRANSLATE_URL and not self.url.endswith("/translate"):
            self.url += "/translate"
        super().__init__(http, max_concurrent, min_interval_ms, **kw)

    def _make_endpoints(self) -> list[Endpoint]:
        return [Endpoint("azure", "API رسمی", True, self._azure)]

    def _azure(self, texts: list[str], ctx: EngineContext) -> list[str | None]:
        if not self.key:
            raise AuthError("کلید Azure Translator وارد نشده است.")
        params = {"api-version": API_VERSION, "to": ms_code(ctx.tgt_lang)}
        if ms_code(ctx.src_lang):
            params["from"] = ms_code(ctx.src_lang)
        headers = {"Ocp-Apim-Subscription-Key": self.key}
        if self.region:
            headers["Ocp-Apim-Subscription-Region"] = self.region
        data = self.http.post_json(self.url, [{"Text": t} for t in texts], headers, timeout=FAST_TIMEOUT, params=params)
        return _parse(data, len(texts))
