"""JSON-over-HTTP client for the engines.

Latency matters for live subtitles, so this client
 * keeps connections ALIVE (one TCP+TLS handshake per thread, not per request) - a handshake
   costs 2-3 round trips, which is what made Google Translate feel slow;
 * honours the Windows/system proxy settings (``requests`` reads them), which many users need;
 * uses a short connect timeout so a dead network fails fast instead of hanging for 30 s;
 * maps every failure to an EngineError subclass the service understands.
"""
from __future__ import annotations

import json
import re
import threading

import requests
from requests.adapters import HTTPAdapter

from .errors import AuthError, BadResponseError, EngineError, NetworkError, QuotaError, RateLimitError, ServerError

_SECRET = re.compile(r"(key=)[^&\s\"']+|(Bearer\s+)[A-Za-z0-9._\-]+", re.I)
Timeout = tuple[float, float]


def redact(text: str) -> str:
    return _SECRET.sub(lambda m: (m.group(1) or m.group(2)) + "***", text)


class HttpClient:
    def __init__(self, timeout: Timeout = (6.0, 30.0), user_agent: str = "Transia/0.3"):
        self.timeout, self.user_agent = timeout, user_agent
        self._local = threading.local()

    def _session(self) -> requests.Session:
        s = getattr(self._local, "session", None)
        if s is None:
            s = requests.Session()                                   # per thread: connections are reused, never shared
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=4, max_retries=0)
            s.mount("https://", adapter)
            s.mount("http://", adapter)
            s.headers["User-Agent"] = self.user_agent
            self._local.session = s
        return s

    def post_json(self, url: str, body, headers: dict[str, str] | None = None, timeout: Timeout | None = None, params=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        return self._send("POST", url, data=data, params=params, headers={"Content-Type": "application/json", **(headers or {})}, timeout=timeout)

    def post_body(self, url: str, body: str, headers: dict[str, str] | None = None, timeout: Timeout | None = None):
        """POST an already serialised JSON string byte-for-byte (some services are picky about the exact text)."""
        return self._send("POST", url, data=body.encode("utf-8"), headers={"Content-Type": "application/json", **(headers or {})}, timeout=timeout)

    def get_json(self, url: str, headers: dict[str, str] | None = None, timeout: Timeout | None = None):
        return self._send("GET", url, headers=headers or {}, timeout=timeout)

    def get_text(self, url: str, headers: dict[str, str] | None = None, timeout: Timeout | None = None) -> str:
        return self._send("GET", url, headers=headers or {}, timeout=timeout, parse="text")

    def post_form(self, url: str, data: dict | None = None, params=None, headers: dict[str, str] | None = None,
                  timeout: Timeout | None = None):
        """application/x-www-form-urlencoded body + query string (``params`` may repeat a key: [("text","a"),("text","b")])."""
        return self._send("POST", url, data=data or {}, params=params, headers=headers or {}, timeout=timeout)

    def warm(self, url: str, timeout: Timeout = (6.0, 8.0)) -> bool:
        """Open the connection ahead of time so the FIRST translation does not pay the TLS handshake."""
        try:
            self._session().head(url, timeout=timeout, allow_redirects=False)
            return True
        except requests.RequestException:
            return False

    def _send(self, method: str, url: str, *, data=None, params=None, headers=None, timeout=None, parse: str = "json"):
        last: Exception | None = None
        for attempt in (0, 1):                                       # a pooled connection may have gone stale: retry once
            try:
                resp = self._session().request(method, url, data=data, params=params, headers=headers, timeout=timeout or self.timeout)
                break
            except requests.exceptions.SSLError as exc:
                raise NetworkError(f"خطای SSL: {redact(str(exc))[:200]}") from None
            except (requests.exceptions.ConnectionError, requests.exceptions.ChunkedEncodingError) as exc:
                last = exc
                if attempt == 0 and "refused" not in str(exc).lower():
                    continue
                raise NetworkError(f"اتصال برقرار نشد: {redact(str(exc))[:200]}") from None
            except requests.exceptions.Timeout as exc:
                raise NetworkError(f"مهلت اتصال تمام شد: {redact(str(exc))[:160]}") from None
            except requests.RequestException as exc:
                raise NetworkError(f"خطای شبکه: {redact(str(exc))[:200]}") from None
        else:                                                        # pragma: no cover
            raise NetworkError(f"اتصال برقرار نشد: {last}")
        if resp.status_code >= 400:
            detail = redact(resp.text[:400])
            retry = _retry_after(resp.headers.get("Retry-After"))
            code = resp.status_code
            if code in (401, 403):
                raise AuthError(f"خطای احراز هویت ({code}): {detail}")
            if code == 429:
                raise RateLimitError(f"محدودیت نرخ درخواست (429): {detail}", retry_after=retry)
            if code == 456:
                raise QuotaError(f"سهمیه‌ی سرویس تمام شده است (456): {detail}")
            if code >= 500:
                raise ServerError(f"خطای سرور ({code}): {detail}", retry_after=retry)
            raise EngineError(f"خطای درخواست ({code}): {detail}")
        if parse == "text":
            return resp.text.strip()
        try:
            return resp.json()
        except ValueError:
            raise BadResponseError("پاسخ سرور JSON معتبر نبود.") from None


def _retry_after(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
