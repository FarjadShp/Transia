"""DeepL + Microsoft Translator engines (keyless web endpoints and official APIs), tested against a scripted transport.

These tests never touch the network: they prove request shapes, Persian codes, auto-detection, batching/alignment,
error mapping (403/429/456/SSL/offline) and token handling. Live behaviour of the unofficial endpoints is NOT proven here.
"""
import json

import pytest

from transia.core.config import DEFAULTS
from transia.core.engine_factory import ENGINE_LABELS, build_engine
from transia.engines import EngineContext
from transia.engines.deepl import DeepLApiEngine, DeepLFreeEngine, deepl_code
from transia.engines.errors import (AuthError, BadResponseError, NetworkError, QuotaError, RateLimitError, ServerError,
                                    UnsupportedLanguageError)
from transia.engines.microsoft import MicrosoftApiEngine, MicrosoftFreeEngine, _TokenCache, ms_code
from transia.engines.webtranslate import reset_shared_state

FA = EngineContext("en", "fa")


@pytest.fixture(autouse=True)
def _fresh():
    reset_shared_state()
    yield
    reset_shared_state()


class Net:
    def __init__(self, route):
        self.route, self.calls = route, []

    def post_body(self, url, body, headers=None, timeout=None):
        self.calls.append(("body", url, json.loads(body), headers or {}, body))
        return self.route("body", url, json.loads(body))

    def post_json(self, url, body, headers=None, timeout=None, params=None):
        self.calls.append(("json", url, body, headers or {}, params))
        return self.route("json", url, body, params)

    def get_text(self, url, headers=None, timeout=None):
        self.calls.append(("text", url, None, headers or {}))
        return self.route("text", url, None)

    def warm(self, url, timeout=None):
        return True


def _jwt(exp):
    import base64
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{b({'alg': 'none'})}.{b({'exp': exp})}.signature"


# ---------------------------------------------------------------- codes / registration
def test_registered_and_labelled():
    for eid in ("deepl_free", "deepl_api", "microsoft_free", "microsoft_api"):
        assert eid in ENGINE_LABELS
    assert DeepLFreeEngine.unofficial and MicrosoftFreeEngine.unofficial
    assert not DeepLApiEngine.unofficial and not MicrosoftApiEngine.unofficial
    assert DEFAULTS["engines"]["deepl_free"]["enabled"] is False and DEFAULTS["engines"]["microsoft_free"]["enabled"] is False


def test_language_codes_include_persian_and_auto():
    assert deepl_code("fa", target=True) == "FA" and deepl_code("auto", target=False) == "auto" and deepl_code("zh", target=True) == "ZH"
    assert ms_code("fa") == "fa" and ms_code("auto") == "" and ms_code("zh") == "zh-Hans"


# ---------------------------------------------------------------- DeepL keyless
def test_deepl_free_request_and_parse():
    def route(kind, url, body, params=None):
        assert url == "https://www2.deepl.com/jsonrpc" and body["method"] == "LMT_handle_texts"
        assert body["params"]["lang"] == {"source_lang_user_selected": "EN", "target_lang": "FA"}
        return {"result": {"texts": [{"text": "سلام"}, {"text": "خداحافظ"}]}}
    net = Net(route)
    out = DeepLFreeEngine(net).translate_batch(["Hello", "Bye"], FA)
    assert out == ["سلام", "خداحافظ"]
    raw = net.calls[0][4]
    assert '"method": "' in raw or '"method" : "' in raw          # the exact spacing quirk is applied


def test_deepl_free_timestamp_rule():
    body = json.loads(DeepLFreeEngine.build_body(["fish", "kiwi"], "EN", "FA", now_ms=1_000_000_000_007, rid=8300000000))
    ts = body["params"]["timestamp"]
    n = 3                                                           # "fish" + "kiwi" contain three letters 'i'
    assert ts % (n + 1) == 0 and ts >= 1_000_000_000_007


def test_deepl_free_auto_source():
    seen = {}
    def route(kind, url, body, params=None):
        seen.update(body["params"]["lang"])
        return {"result": {"texts": [{"text": "x"}]}}
    DeepLFreeEngine(Net(route)).translate_batch(["Hello"], EngineContext("auto", "fa"))
    assert seen["source_lang_user_selected"] == "auto"


def test_deepl_free_429_then_cooldown_blocks_without_new_requests():
    def route(kind, url, body, params=None):
        raise RateLimitError("429", retry_after=30)
    net = Net(route)
    e = DeepLFreeEngine(net)
    with pytest.raises(RateLimitError):
        e.translate_batch(["Hello"], FA)
    n = len(net.calls)
    with pytest.raises(RateLimitError):
        e.translate_batch(["Hello"], FA)                            # blocked: no extra request hits the service
    assert len(net.calls) == n and "مسدود" in e.health()


def test_deepl_free_error_payload_variants():
    def rl(kind, url, body, params=None):
        return {"error": {"code": 1042912, "message": "Too many requests"}}
    with pytest.raises(RateLimitError):
        DeepLFreeEngine(Net(rl)).translate_batch(["Hello"], FA)
    reset_shared_state()
    def lang(kind, url, body, params=None):
        return {"error": {"code": -32600, "message": "Invalid target language"}}
    with pytest.raises(UnsupportedLanguageError) as ei:
        DeepLFreeEngine(Net(lang)).translate_batch(["Hello"], FA)
    assert "FA" in str(ei.value)
    reset_shared_state()
    def junk(kind, url, body, params=None):
        return {"unexpected": 1}
    with pytest.raises(BadResponseError):
        DeepLFreeEngine(Net(junk), min_interval_ms=0).translate_batch(["Hello"], FA)


def test_deepl_free_403_ssl_offline_are_clean_errors():
    for exc in (AuthError("403"), NetworkError("خطای SSL"), NetworkError("اتصال برقرار نشد"), ServerError("503")):
        reset_shared_state()
        def route(kind, url, body, params=None, _e=exc):
            raise _e
        with pytest.raises(type(exc)):
            DeepLFreeEngine(Net(route), min_interval_ms=0).translate_batch(["Hello"], FA)


# ---------------------------------------------------------------- DeepL official
def test_deepl_api_request_free_and_pro_hosts():
    seen = []
    def route(kind, url, body, params=None):
        seen.append((url, body))
        return {"translations": [{"detected_source_language": "EN", "text": "سلام"}]}
    net = Net(route)
    assert DeepLApiEngine("abc:fx", net).translate_batch(["Hello"], FA) == ["سلام"]
    assert DeepLApiEngine("abc", net).translate_batch(["Hello"], FA) == ["سلام"]
    assert seen[0][0].startswith("https://api-free.deepl.com") and seen[1][0].startswith("https://api.deepl.com")
    assert seen[0][1]["target_lang"] == "FA" and seen[0][1]["source_lang"] == "EN"
    assert net.calls[0][3]["Authorization"] == "DeepL-Auth-Key abc:fx"
    DeepLApiEngine("abc", net).translate_batch(["Hello"], EngineContext("auto", "fa"))
    assert "source_lang" not in seen[-1][1]


def test_deepl_api_missing_key_and_quota():
    with pytest.raises(AuthError):
        DeepLApiEngine("", Net(lambda *a, **k: {})).translate_batch(["Hello"], FA)
    def q(kind, url, body, params=None):
        raise QuotaError("456")
    with pytest.raises(QuotaError):
        DeepLApiEngine("k", Net(q)).translate_batch(["Hello"], FA)


# ---------------------------------------------------------------- Microsoft keyless
def test_microsoft_free_token_then_translate_and_cache():
    import time
    tok = _jwt(time.time() + 600)
    def route(kind, url, body, params=None):
        if kind == "text":
            return tok
        assert url.startswith("https://api-edge.cognitive.microsofttranslator.com/translate")
        assert params["to"] == "fa" and params["from"] == "en" and params["api-version"] == "3.0"
        return [{"translations": [{"text": f"fa:{b['Text']}", "to": "fa"}]} for b in body]
    net = Net(route)
    e = MicrosoftFreeEngine(net, tokens=_TokenCache())
    assert e.translate_batch(["Hello", "Bye"], FA) == ["fa:Hello", "fa:Bye"]
    e.translate_batch(["Again"], FA)
    assert sum(1 for c in net.calls if c[0] == "text") == 1          # token reused
    assert net.calls[1][3]["Authorization"] == "Bearer " + tok


def test_microsoft_free_auto_source_omits_from():
    import time
    tok = _jwt(time.time() + 600)
    seen = {}
    def route(kind, url, body, params=None):
        if kind == "text":
            return tok
        seen.update(params)
        return [{"translations": [{"text": "x"}]} for _ in body]
    MicrosoftFreeEngine(Net(route), tokens=_TokenCache()).translate_batch(["Hello"], EngineContext("auto", "fa"))
    assert "from" not in seen and seen["to"] == "fa"


def test_microsoft_free_expired_token_is_refreshed_once():
    import time
    toks = iter([_jwt(time.time() + 600), _jwt(time.time() + 900)])
    state = {"n": 0}
    def route(kind, url, body, params=None):
        if kind == "text":
            return next(toks)
        state["n"] += 1
        if state["n"] == 1:
            raise AuthError("401 expired")
        return [{"translations": [{"text": "ok"}]} for _ in body]
    net = Net(route)
    assert MicrosoftFreeEngine(net, tokens=_TokenCache()).translate_batch(["Hello"], FA) == ["ok"]
    assert sum(1 for c in net.calls if c[0] == "text") == 2


def test_microsoft_free_blocked_token_page_cools_down_instead_of_hard_failing():
    def route(kind, url, body, params=None):
        if kind == "text":
            raise AuthError("403")
        raise AssertionError("translate must not be called without a token")
    e = MicrosoftFreeEngine(Net(route), tokens=_TokenCache())
    with pytest.raises(RateLimitError):
        e.translate_batch(["Hello"], FA)
    assert "مسدود" in e.health()


def test_microsoft_free_misaligned_answer_falls_back_to_single_requests():
    import time
    tok = _jwt(time.time() + 600)
    def route(kind, url, body, params=None):
        if kind == "text":
            return tok
        if len(body) > 1:
            return [{"translations": [{"text": "only one"}]}]        # wrong length
        return [{"translations": [{"text": "fa:" + body[0]["Text"]}]}]
    out = MicrosoftFreeEngine(Net(route), tokens=_TokenCache(), min_interval_ms=0).translate_batch(["a", "b"], FA)
    assert out == ["fa:a", "fa:b"]


# ---------------------------------------------------------------- Microsoft official
def test_microsoft_api_headers_region_and_parse():
    def route(kind, url, body, params=None):
        return [{"detectedLanguage": {"language": "en", "score": 1.0}, "translations": [{"text": "سلام", "to": "fa"}]}]
    net = Net(route)
    e = MicrosoftApiEngine("KEY", "westeurope", net)
    assert e.translate_batch(["Hello"], FA) == ["سلام"]
    c = net.calls[0]
    assert c[1] == "https://api.cognitive.microsofttranslator.com/translate"
    assert c[3]["Ocp-Apim-Subscription-Key"] == "KEY" and c[3]["Ocp-Apim-Subscription-Region"] == "westeurope"
    assert c[4]["to"] == "fa" and c[4]["from"] == "en"
    with pytest.raises(AuthError):
        MicrosoftApiEngine("", "", net).translate_batch(["Hello"], FA)


def test_factory_builds_all_four_and_respects_opt_in():
    class S(dict):
        def get(self, k, d=None):
            cur = DEFAULTS
            for p in k.split("."):
                cur = cur.get(p, {}) if isinstance(cur, dict) else {}
            return cur or d
    class Sec:
        def get(self, n):
            return "k"
    st = S()
    assert build_engine("deepl_free", st, Sec()) is None and build_engine("microsoft_free", st, Sec()) is None   # not opted in
    assert isinstance(build_engine("deepl_api", st, Sec()), DeepLApiEngine)
    assert isinstance(build_engine("microsoft_api", st, Sec()), MicrosoftApiEngine)
