"""Tiny HTTP helper for the speech engines (binary responses; the translation HttpClient only knows JSON)."""
from __future__ import annotations

import json
import threading

import requests

from ..engines.http import redact
from .base import AuthError, BadResponseError, EngineError, NetworkError, RateLimitError, ServerError

TIMEOUT = (6.0, 40.0)
_local = threading.local()


def _session() -> requests.Session:
    s = getattr(_local, "s", None)
    if s is None:
        s = _local.s = requests.Session()
        s.headers["User-Agent"] = "Transia-SpeechStudio/0.2"
    return s


def request(method: str, url: str, *, headers=None, json_body=None, data=None, timeout=TIMEOUT, session=None) -> requests.Response:
    """Send a request; map every failure to the engine error classes (messages never contain API keys)."""
    sess = session or _session()
    try:
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers = {"Content-Type": "application/json", **(headers or {})}
        resp = sess.request(method, url, data=data, headers=headers or {}, timeout=timeout)
    except requests.exceptions.SSLError as exc:
        raise NetworkError(f"خطای SSL: {redact(str(exc))[:160]}") from None
    except requests.exceptions.Timeout:
        raise NetworkError("مهلت اتصال به سرویس صوتی تمام شد.") from None
    except requests.exceptions.ConnectionError:
        raise NetworkError("اتصال اینترنت برقرار نشد یا سرویس در دسترس نیست.") from None
    except requests.RequestException as exc:
        raise NetworkError(f"خطای شبکه: {redact(str(exc))[:160]}") from None
    if resp.status_code >= 400:
        detail = redact(resp.text[:300])
        code = resp.status_code
        if code in (401, 403):
            raise AuthError(f"کلید API نامعتبر است یا دسترسی ندارد ({code}).  {detail}")
        if code == 429:
            raise RateLimitError(f"محدودیت نرخ درخواست یا سهمیه‌ی سرویس صوتی (429).  {detail}")
        if code >= 500:
            raise ServerError(f"خطای سرور سرویس صوتی ({code}).")
        raise EngineError(f"خطای درخواست ({code}): {detail}")
    return resp


def json_of(resp: requests.Response) -> dict:
    try:
        d = resp.json()
    except ValueError:
        raise BadResponseError("پاسخ سرویس صوتی JSON معتبر نبود.") from None
    return d if isinstance(d, (dict, list)) else {}
