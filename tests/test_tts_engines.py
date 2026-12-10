"""Engine adapters: request building, error mapping, local engines. Online services are exercised with a fake transport
(the real services cannot be reached from the test environment, see the report)."""
import base64
import json
import shutil
import sys
import wave
import io

import pytest

from transia.tts import net
from transia.tts.base import (AuthError, BadResponseError, NetworkError, SynthRequest, TtsContext, clean_speech_text, ensure_wav, pcm_to_wav,
                              secret_name, wav_duration)
from transia.tts.engines import ENGINE_CLASSES, build_engines
from transia.tts.engines import local, online


class Secrets:
    def __init__(self, **kw): self.d = kw
    def get(self, k): return self.d.get(k, "")


def ctx(tmp_path, secrets=None, **settings):
    return TtsContext(Secrets(**(secrets or {})), lambda k, d=None: settings.get(k, d), tmp_path / "models")


class Resp:
    def __init__(self, content=b"", js=None, status=200):
        self.content, self._js, self.status_code, self.text = content, js, status, ""
    def json(self):
        if self._js is None:
            raise ValueError
        return self._js


def test_registry_contains_all_requested_engines_and_building_imports_nothing(tmp_path):
    before = set(sys.modules)
    eng = build_engines(ctx(tmp_path))
    assert set(eng) == {"edge", "azure", "gemini", "openai", "piper", "sapi", "espeak"}
    assert {e.online for e in eng.values()} == {True, False} and not ({"edge_tts", "piper_tts", "piper"} & (set(sys.modules) - before))
    assert [e.needs_key for e in (eng["edge"], eng["azure"], eng["gemini"], eng["openai"], eng["piper"])] == [False, True, True, True, False]


def test_clean_text_keeps_zwnj_and_limits_length():
    assert clean_speech_text("می\u200cروم \u200f\u202b  سلام\n\n") == "می\u200cروم سلام"
    long = ("جمله‌ی کوتاه. " * 400)
    out = clean_speech_text(long)
    assert len(out) <= 1200 and out.endswith(".")


def test_keys_are_required_and_missing_ones_are_explained(tmp_path):
    eng = build_engines(ctx(tmp_path))
    for eid in ("azure", "gemini", "openai"):
        st = eng[eid].status()
        assert not st.ready and "کلید" in st.message
    assert not build_engines(ctx(tmp_path, {secret_name("azure"): "k"}))["azure"].status().ready          # key but no region
    assert build_engines(ctx(tmp_path, {secret_name("azure"): "k"}, **{"tts.azure_region": "westeurope"}))["azure"].status().ready
    assert not build_engines(ctx(tmp_path, {secret_name("azure"): "k"}, **{"tts.azure_region": "evil.com/x"}))["azure"].status().ready


def test_azure_request_is_escaped_ssml_to_the_regional_host(tmp_path, monkeypatch):
    seen = {}

    def fake(method, url, **kw):
        seen.update(method=method, url=url, **kw)
        return Resp(b"RIFFdata" * 20)
    monkeypatch.setattr(online, "request", fake)
    e = build_engines(ctx(tmp_path, {"tts_azure": "KEY"}, **{"tts.azure_region": "westeurope"}))["azure"]
    a = e.synth(SynthRequest('a < b & "c"', "fa-IR-DilaraNeural", rate=20))
    assert a.ext == ".wav" and seen["url"] == "https://westeurope.tts.speech.microsoft.com/cognitiveservices/v1"
    body = seen["data"].decode()
    assert "a &lt; b &amp; " in body and "fa-IR-DilaraNeural" in body and "+20%" in body and seen["headers"]["Ocp-Apim-Subscription-Key"] == "KEY"


def test_azure_voice_list_filters_persian(tmp_path, monkeypatch):
    voices = [{"ShortName": "fa-IR-FaridNeural", "LocalName": "فرید", "Locale": "fa-IR", "Gender": "Male"},
              {"ShortName": "fa-IR-DilaraNeural", "LocalName": "دلارا", "Locale": "fa-IR", "Gender": "Female"},
              {"ShortName": "en-US-JennyNeural", "Locale": "en-US", "Gender": "Female"}]
    monkeypatch.setattr(online, "request", lambda *a, **k: Resp(js=voices))
    e = build_engines(ctx(tmp_path, {"tts_azure": "K"}, **{"tts.azure_region": "eastus"}))["azure"]
    vl = e.voices("fa")
    assert [(v.id, v.gender) for v in vl.voices] == [("fa-IR-DilaraNeural", "female"), ("fa-IR-FaridNeural", "male")]


def test_gemini_returns_wav_from_pcm_or_wav_and_sends_key_in_a_header(tmp_path, monkeypatch):
    pcm = b"\x01\x00" * 2400
    seen = {}

    def fake(method, url, **kw):
        seen.update(url=url, **kw)
        return Resp(js={"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "audio/L16;codec=pcm;rate=24000", "data": base64.b64encode(pcm).decode()}}]}}]})
    monkeypatch.setattr(online, "request", fake)
    e = build_engines(ctx(tmp_path, {"tts_gemini": "GKEY"}))["gemini"]
    a = e.synth(SynthRequest("سلام", "Kore", style="آرام"))
    assert a.ext == ".wav" and wav_duration(a.data) == pytest.approx(0.1, abs=0.01)
    assert "GKEY" not in seen["url"] and seen["headers"]["x-goog-api-key"] == "GKEY" and ":generateContent" in seen["url"]
    part = seen["json_body"]["contents"][0]["parts"][0]
    assert part["text"] == "سلام" and part["speechMetadata"] == {"style": "آرام"}      # transcript only; style in its own field
    monkeypatch.setattr(online, "request", lambda *a, **k: Resp(js={"candidates": [{"content": {"parts": [{"text": "no audio"}]}}]}))
    with pytest.raises(BadResponseError):
        e.synth(SynthRequest("سلام", "Kore"))
    assert ensure_wav(pcm_to_wav(pcm)) == pcm_to_wav(pcm)


def test_openai_request_and_style_only_for_the_capable_model(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(online, "request", lambda m, u, **kw: (seen.update(url=u, **kw), Resp(b"RIFF" + b"x" * 200))[1])
    e = build_engines(ctx(tmp_path, {"tts_openai": "OKEY"}, **{"tts.openai_model": "gpt-4o-mini-tts"}))["openai"]
    e.synth(SynthRequest("سلام", "coral", rate=100, style="calm"))
    b = seen["json_body"]
    assert b["model"] == "gpt-4o-mini-tts" and b["speed"] == 2.0 and b["instructions"] == "calm" and b["response_format"] == "wav"
    assert seen["headers"]["Authorization"] == "Bearer OKEY" and seen["url"] == "https://api.openai.com/v1/audio/speech"
    e2 = build_engines(ctx(tmp_path, {"tts_openai": "OKEY"}, **{"tts.openai_model": "tts-1"}))["openai"]
    e2.synth(SynthRequest("سلام", "alloy", style="calm"))
    assert "instructions" not in seen["json_body"]


class FakeSession:
    def __init__(self, status=200, text="", exc=None): self.status, self.text, self.exc = status, text, exc
    def request(self, *a, **k):
        if self.exc:
            raise self.exc
        return Resp(status=self.status) if self.status < 400 else type("R", (), {"status_code": self.status, "text": self.text, "headers": {}})()


@pytest.mark.parametrize("status,exc", [(401, AuthError), (403, AuthError)])
def test_http_failures_map_to_engine_errors_and_never_echo_keys(status, exc):
    with pytest.raises(exc) as ei:
        net.request("POST", "https://x", session=FakeSession(status, "bad Bearer sk-SECRETSECRET key=abcdef"))
    assert "sk-SECRETSECRET" not in str(ei.value) and "abcdef" not in str(ei.value)


def test_network_down_is_a_readable_error():
    import requests
    with pytest.raises(NetworkError) as ei:
        net.request("GET", "https://x", session=FakeSession(exc=requests.exceptions.ConnectionError("boom")))
    assert "اینترنت" in str(ei.value)


def test_edge_status_depends_on_the_optional_package(tmp_path, monkeypatch):
    e = build_engines(ctx(tmp_path))["edge"]
    import importlib.util as iu
    real = iu.find_spec
    monkeypatch.setattr(iu, "find_spec", lambda n, *a: None if n == "edge_tts" else real(n, *a))
    st = e.status()
    assert not st.ready and "edge-tts" in st.message


def test_edge_synth_uses_rate_and_returns_mp3_with_a_fake_library(tmp_path, monkeypatch):
    class FakeComm:
        args = None
        def __init__(self, text, voice, rate="+0%", **kw): FakeComm.args = (text, voice, rate)
        async def stream(self):
            yield {"type": "WordBoundary"}
            yield {"type": "audio", "data": b"ID3abc"}
            yield {"type": "audio", "data": b"def"}

    async def lv():
        return [{"ShortName": "fa-IR-FaridNeural", "Locale": "fa-IR", "Gender": "Male", "FriendlyName": "Microsoft Farid Online (Natural) - Persian (Iran)"},
                {"ShortName": "en-US-AriaNeural", "Locale": "en-US", "Gender": "Female"}]
    fake = type(sys)("edge_tts")
    fake.Communicate, fake.list_voices = FakeComm, lv
    monkeypatch.setitem(sys.modules, "edge_tts", fake)
    e = build_engines(ctx(tmp_path))["edge"]
    a = e.synth(SynthRequest("سلام", "fa-IR-FaridNeural", rate=-20))
    assert a.data == b"ID3abcdef" and a.ext == ".mp3" and FakeComm.args == ("سلام", "fa-IR-FaridNeural", "-20%")
    assert [v.id for v in e.voices("fa").voices] == ["fa-IR-FaridNeural"]


def test_sapi_is_honest_about_non_windows(tmp_path):
    e = build_engines(ctx(tmp_path))["sapi"]
    if sys.platform != "win32":
        assert not e.status().ready and "ویندوز" in e.status().message


@pytest.mark.skipif(not shutil.which("espeak-ng"), reason="eSpeak NG not installed")
def test_espeak_really_speaks_persian(tmp_path):
    e = build_engines(ctx(tmp_path))["espeak"]
    assert e.status().ready
    vl = e.voices("fa")
    assert any(v.id.startswith("fa") for v in vl.voices)
    a = e.synth(SynthRequest("سلام دنیا", "fa", rate=0))
    assert a.ext == ".wav" and wav_duration(a.data) > 0.3
    fast = e.synth(SynthRequest("سلام دنیا، حال شما چطور است؟", "fa", rate=80))
    slow = e.synth(SynthRequest("سلام دنیا، حال شما چطور است؟", "fa", rate=-40))
    assert wav_duration(fast.data) < wav_duration(slow.data)
    with wave.open(io.BytesIO(a.data)) as w:
        assert w.getnframes() > 0


def test_piper_reports_missing_models_instead_of_failing(tmp_path):
    e = build_engines(ctx(tmp_path))["piper"]
    st = e.status()
    assert not st.ready                                         # no model downloaded in a fresh install (and maybe no package)
    assert e.voices("fa").voices == []
