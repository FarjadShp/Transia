import copy
import json

import pytest

from transia.core.batch_parse import build_payload, parse_batch_response, parse_single_response
from transia.core.prompts import PromptStore, render_system_prompt, DEFAULT_STYLE_PROMPT, PROTOCOL_SUFFIX
from transia.engines import EngineContext
from transia.engines.errors import AuthError, EngineError, NetworkError, RateLimitError
from transia.engines.google import GoogleCloudEngine
from transia.engines.http import HttpClient, redact
from transia.engines.llm import GeminiEngine, LocalAIEngine, OpenAIEngine


class FakeHttp:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def _next(self):
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def post_json(self, url, body, headers=None, timeout=None):
        self.calls.append((url, copy.deepcopy(body), headers or {}))
        return self._next()

    def get_json(self, url, headers=None, timeout=None):
        self.calls.append((url, None, headers or {}))
        return self._next()

    def post_form(self, url, data=None, params=None, headers=None, timeout=None):
        self.calls.append((url, {"data": data, "params": params}, headers or {}))
        return self._next()

    def warm(self, url, timeout=None):
        return True


def tr(*pairs):
    return json.dumps({"translations": [{"id": i, "text": t} for i, t in pairs]}, ensure_ascii=False)


# ---------- batch parser -------------------------------------------------------
def test_parse_clean_and_out_of_order():
    got = parse_batch_response(tr((2, "دو"), (1, "یک")), 2)
    assert got == {0: "یک", 1: "دو"}


def test_parse_fences_think_and_chatter():
    raw = "<think>hmm {not json}</think>Sure!\n```json\n" + tr((1, "سلام")) + "\n```\nHope it helps"
    assert parse_batch_response(raw, 1) == {0: "سلام"}


def test_parse_rejects_unknown_and_duplicate_ids():
    raw = tr((1, "الف"), (1, "ب"), (7, "ج"), (0, "د"))
    assert parse_batch_response(raw, 2) == {0: "الف"}          # first wins; 7 and 0 ignored


def test_parse_plain_list_only_if_length_matches():
    assert parse_batch_response('["a","b"]', 2) == {0: "a", 1: "b"}
    assert parse_batch_response('["a","b","c"]', 2) == {}      # cannot align safely


def test_parse_garbage_and_single():
    assert parse_batch_response("sorry I can't", 2) == {}
    assert parse_batch_response("", 1) == {}
    assert parse_single_response("«سلام»") == "«سلام»".strip('"')
    assert parse_single_response('{"oops": 1}') == ""


def test_payload_roundtrip():
    assert json.loads(build_payload(["a", "b"])) == [{"id": 1, "text": "a"}, {"id": 2, "text": "b"}]


# ---------- prompts --------------------------------------------------------------
def test_prompt_rendering_keeps_protocol_and_survives_bad_braces():
    out = render_system_prompt("Translate {source_language}->{target_language} {unknown} {", source_language="English",
                               target_language="Persian", game="GTA", glossary={"Jason": "جیسون"}, context=["a", "b"])
    assert "{unknown}" in out and "Jason -> جیسون" in out and out.endswith(PROTOCOL_SUFFIX.rstrip()) or PROTOCOL_SUFFIX in out
    assert "GTA" not in render_system_prompt("x", source_language="a", target_language="b")


def test_prompt_store_resolution_priority(tmp_path):
    ps = PromptStore(tmp_path / "p.json")
    a, b = ps.add("A", "pa"), ps.add("B", "pb")
    ps.by_engine["gemini"], ps.by_game["zelda"] = a.id, b.id
    assert ps.resolve("gemini", "zelda").id == b.id and ps.resolve("gemini").id == a.id
    assert ps.resolve("openai").id == "default"
    ps.save()
    ps2 = PromptStore(tmp_path / "p.json")
    assert ps2.resolve("gemini", "zelda").text == "pb"
    ps2.delete(b.id)
    assert ps2.resolve("gemini", "zelda").id == a.id
    with pytest.raises(ValueError):
        ps2.update("default", text="x")


def test_prompt_store_corrupt_file(tmp_path):
    p = tmp_path / "p.json"
    p.write_text("{broken", encoding="utf-8")
    assert PromptStore(p).resolve().id == "default" and (tmp_path / "p.corrupt").exists()


# ---------- engines ---------------------------------------------------------------
def test_google_cloud_batch_and_html_unescape():
    http = FakeHttp({"data": {"translations": [{"translatedText": "آن &quot;را&quot; بگیر"}, {"translatedText": "دو"}]}})
    out = GoogleCloudEngine("KEY", http).translate_batch(["a", "b"], EngineContext())
    assert out == ['آن "را" بگیر', "دو"]
    url, body, hdr = http.calls[0]
    assert "KEY" not in url and hdr["x-goog-api-key"] == "KEY" and body["q"] == ["a", "b"]   # key never in URL


def test_google_cloud_errors():
    with pytest.raises(AuthError):
        GoogleCloudEngine("", FakeHttp()).translate_batch(["a"], EngineContext())
    with pytest.raises(EngineError):
        GoogleCloudEngine("k", FakeHttp({"data": {"translations": []}})).translate_batch(["a"], EngineContext())
    with pytest.raises(EngineError):
        GoogleCloudEngine("k", FakeHttp({"weird": 1})).translate_batch(["a"], EngineContext())


def test_gemini_request_shape_and_parse():
    http = FakeHttp({"candidates": [{"content": {"parts": [{"text": tr((1, "یک"), (2, "دو"))}]}}]})
    g = GeminiEngine("K", "gemini-flash-latest", http=http)
    ctx = EngineContext(game="Zelda", glossary={"Link": "لینک"}, style_prompt="")
    assert g.translate_batch(["one", "two"], ctx) == ["یک", "دو"]
    url, body, hdr = http.calls[0]
    assert "K" not in url and hdr["x-goog-api-key"] == "K"
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    sys = body["systemInstruction"]["parts"][0]["text"]
    assert "Zelda" in sys and "Link -> لینک" in sys and "Persian" in sys
    assert json.loads(body["contents"][0]["parts"][0]["text"])[1]["id"] == 2


def test_gemini_partial_answer_gives_none_and_block_reason():
    http = FakeHttp({"candidates": [{"content": {"parts": [{"text": tr((2, "دو"))}]}}]})
    assert GeminiEngine("K", http=http).translate_batch(["a", "b"], EngineContext()) == [None, "دو"]
    with pytest.raises(EngineError):
        GeminiEngine("K", http=FakeHttp({"promptFeedback": {"blockReason": "SAFETY"}})).translate_batch(["a"], EngineContext())
    with pytest.raises(AuthError):
        GeminiEngine("", http=FakeHttp()).translate_batch(["a"], EngineContext())


def chat(content):
    return {"choices": [{"message": {"content": content}}]}


def test_openai_requires_key_model_and_passes_params():
    with pytest.raises(AuthError):
        OpenAIEngine("", "m", http=FakeHttp()).translate_batch(["a"], EngineContext())
    with pytest.raises(EngineError):
        OpenAIEngine("k", "", http=FakeHttp()).translate_batch(["a"], EngineContext())
    http = FakeHttp(chat(tr((1, "سلام"))))
    e = OpenAIEngine("k", "gpt-x", params={"max_completion_tokens": 500}, http=http)
    assert e.translate_batch(["Hi"], EngineContext()) == ["سلام"]
    _, body, hdr = http.calls[0]
    assert hdr["Authorization"] == "Bearer k" and body["max_completion_tokens"] == 500 and "temperature" not in body


def test_local_ai_no_key_no_internet_flag_and_think_stripped():
    http = FakeHttp(chat("<think>let me think</think>" + tr((1, "سلام"))))
    e = LocalAIEngine(model="qwen3:14b", http=http)
    assert e.needs_network is False and e.translate_batch(["Hi"], EngineContext()) == ["سلام"]
    assert http.calls[0][2] == {} and http.calls[0][0].startswith("http://localhost:11434/v1/")


def test_local_ai_retries_without_response_format():
    http = FakeHttp(EngineError("خطای درخواست (400): 'response_format' is not supported"), chat(tr((1, "ok"))))
    e = LocalAIEngine(model="m", http=http)
    assert e.translate_batch(["x"], EngineContext()) == ["ok"]
    assert "response_format" in http.calls[0][1] and "response_format" not in http.calls[1][1]


def test_single_sentence_plain_text_fallback():
    assert LocalAIEngine(model="m", http=FakeHttp(chat("سلام دنیا"))).translate_batch(["Hello world"], EngineContext()) == ["سلام دنیا"]


def test_redaction_and_http_error_mapping():
    assert "SECRET" not in redact("https://x/?key=SECRET&a=1 Authorization: Bearer SECRET")
    assert HttpClient(timeout=0.2).post_json  # smoke
    with pytest.raises(NetworkError):
        HttpClient(timeout=0.5).post_json("http://127.0.0.1:9/none", {})      # nothing listens: clean NetworkError


def test_gemini_never_sends_temperature_by_default_and_uses_low_thinking_for_new_models():
    http = FakeHttp({"candidates": [{"content": {"parts": [{"text": tr((1, "یک"))}]}}]})
    GeminiEngine("K", "gemini-flash-latest", http=http).translate_batch(["one"], EngineContext())
    gen = http.calls[0][1]["generationConfig"]
    assert "temperature" not in gen and gen["thinkingConfig"] == {"thinkingLevel": "low"}
    http = FakeHttp({"candidates": [{"content": {"parts": [{"text": tr((1, "یک"))}]}}]})
    GeminiEngine("K", "gemini-2.5-flash", http=http).translate_batch(["one"], EngineContext())
    assert "thinkingConfig" not in http.calls[0][1]["generationConfig"]            # 2.x uses another field: never guessed
    http = FakeHttp({"candidates": [{"content": {"parts": [{"text": tr((1, "یک"))}]}}]})
    GeminiEngine("K", "gemini-2.5-flash", temperature=0.4, thinking="high", extra={"topK": 5}, http=http).translate_batch(["one"], EngineContext())
    gen = http.calls[0][1]["generationConfig"]
    assert gen["temperature"] == 0.4 and gen["thinkingConfig"]["thinkingLevel"] == "high" and gen["topK"] == 5
    http = FakeHttp({"candidates": [{"content": {"parts": [{"text": tr((1, "یک"))}]}}]})
    GeminiEngine("K", "gemini-3.6-flash", thinking="off", http=http).translate_batch(["one"], EngineContext())
    assert "thinkingConfig" not in http.calls[0][1]["generationConfig"]


def test_gemini_drops_refused_fields_once_and_remembers():
    ok = {"candidates": [{"content": {"parts": [{"text": tr((1, "یک"))}]}}]}
    http = FakeHttp(EngineError("خطای درخواست (400): thinking_level is not supported for this model"), ok, ok)
    g = GeminiEngine("K", "gemini-3.1-pro-preview", http=http)
    assert g.translate_batch(["one"], EngineContext()) == ["یک"]
    assert "thinkingConfig" in http.calls[0][1]["generationConfig"] and "thinkingConfig" not in http.calls[1][1]["generationConfig"]
    g.translate_batch(["two"], EngineContext())
    assert "thinkingConfig" not in http.calls[2][1]["generationConfig"]             # remembered: no repeat failure
    http = FakeHttp(EngineError("خطای درخواست (400): temperature is deprecated"), ok)
    g = GeminiEngine("K", "gemini-3.6-flash", temperature=0.2, http=http)
    assert g.translate_batch(["one"], EngineContext()) == ["یک"] and "temperature" not in http.calls[1][1]["generationConfig"]
    with pytest.raises(EngineError):                                                # unrelated errors are NOT swallowed
        GeminiEngine("K", http=FakeHttp(EngineError("خطای سرور (500): boom"))).translate_batch(["x"], EngineContext())


def test_gemini_ignores_thought_parts():
    http = FakeHttp({"candidates": [{"content": {"parts": [{"text": "thinking…", "thought": True}, {"text": tr((1, "یک"))}]}}]})
    assert GeminiEngine("K", http=http).translate_batch(["one"], EngineContext()) == ["یک"]
