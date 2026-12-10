"""The delivery instruction (tone) must never be part of the spoken text - for every engine, language and entry point."""
import json
from types import SimpleNamespace

import pytest

from transia.tts.base import SynthRequest, TtsContext
from transia.tts.engines import build_engines, online
from transia.tts.request import clean_style, prepare_inputs

TEXT = "سلام، بالاخره پیدات کردم!"
STYLES = ["خشن و تند بخون", "Speak aggressively and rapidly.", "آرام، غمگین و با مکث بخون", "Speak slowly with a sad and emotional tone."]


class Secrets:
    def get(self, k): return "KEY"


def eng(tmp_path, eid, **settings):
    ctx = TtsContext(Secrets(), lambda k, d=None: settings.get(k, d), tmp_path)
    return build_engines(ctx)[eid]


def flat(obj):
    """Every string value in a JSON-able structure."""
    if isinstance(obj, dict):
        for v in obj.values():
            yield from flat(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from flat(v)
    elif isinstance(obj, str):
        yield obj


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("model", ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "gemini-4.0-pro-tts"])
def test_gemini_38_style_goes_only_into_speech_metadata(tmp_path, model, style):
    e = eng(tmp_path, "gemini", **{"tts.gemini_model": model})
    text, st = prepare_inputs(TEXT, style, e)
    body = e.build_body(SynthRequest(text, "Kore", style=st))
    part = body["contents"][0]["parts"][0]
    assert part["text"] == TEXT and part["speechMetadata"] == {"style": style}                 # transcript untouched, style in its own field
    assert body["generationConfig"]["speechConfig"] == {"voiceConfig": {"voice": "Kore"}}
    assert [s for s in flat(body) if style in s] == [style]                                    # the instruction appears exactly once: as the style
    assert "systemInstruction" not in body


@pytest.mark.parametrize("model", ["gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts", "gemini-2.5-pro-tts"])
@pytest.mark.parametrize("style", STYLES)
def test_gemini_legacy_models_report_style_unsupported_and_never_put_it_in_the_text(tmp_path, model, style):
    e = eng(tmp_path, "gemini", **{"tts.gemini_model": model})
    ok, why = e.style_support()
    assert not ok and "فیلد جداگانه" in why
    text, st = prepare_inputs(TEXT, style, e)
    assert st == ""
    body = e.build_body(SynthRequest(text, "Kore", style=st))
    assert list(flat(body)).count(TEXT) == 1 and not any(style in s for s in flat(body))
    assert body["generationConfig"]["speechConfig"] == {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}}
    assert "speechMetadata" not in json.dumps(body)


def test_gemini_empty_or_blank_style_sends_no_metadata_and_keeps_the_text(tmp_path):
    e = eng(tmp_path, "gemini", **{"tts.gemini_model": "gemini-3.8-flash-tts"})
    for blank in ("", "   ", None, "\x00\u202e"):
        text, st = prepare_inputs(TEXT, blank, e)
        body = e.build_body(SynthRequest(text, "Kore", style=st))
        assert text == TEXT and "speechMetadata" not in body["contents"][0]["parts"][0] and body["contents"][0]["parts"][0]["text"] == TEXT


@pytest.mark.parametrize("style", STYLES)
def test_openai_style_goes_only_into_instructions(tmp_path, style):
    e = eng(tmp_path, "openai", **{"tts.openai_model": "gpt-4o-mini-tts"})
    assert e.style_support() == (True, "")
    text, st = prepare_inputs(TEXT, style, e)
    body = e.build_body(SynthRequest(text, "coral", style=st))
    assert body["input"] == TEXT and body["instructions"] == style
    assert [k for k, v in body.items() if isinstance(v, str) and style in v] == ["instructions"]
    snap = e.__class__(e.ctx)                                                                    # snapshot id of the same family
    snap.ctx = TtsContext(Secrets(), lambda k, d=None: {"tts.openai_model": "gpt-4o-mini-tts-2025-12-15"}.get(k, d), tmp_path)
    assert snap.build_body(SynthRequest(TEXT, "coral", style=style))["instructions"] == style


@pytest.mark.parametrize("model", ["tts-1", "tts-1-hd"])
def test_openai_tts1_has_no_instructions_and_says_so(tmp_path, model):
    e = eng(tmp_path, "openai", **{"tts.openai_model": model})
    ok, why = e.style_support()
    assert not ok and "instructions" in why
    text, st = prepare_inputs(TEXT, STYLES[1], e)
    body = e.build_body(SynthRequest(text, "alloy", style=st))
    assert st == "" and "instructions" not in body and body["input"] == TEXT
    # even if a caller bypasses the preparation layer, the engine itself refuses to send it for these models
    assert "instructions" not in e.build_body(SynthRequest(TEXT, "alloy", style="x"))


def test_openai_unknown_model_is_flagged_unverified_not_silently_enabled(tmp_path):
    e = eng(tmp_path, "openai", **{"tts.openai_model": "gpt-5-tts"})
    ok, why = e.style_support()
    assert ok and "تأیید نشده" in why
    assert online.openai_instructions_support("gpt-4o-mini-tts") == "yes" and online.openai_instructions_support("tts-1") == "no"


def test_style_is_cleaned_and_other_engines_do_not_take_style(tmp_path):
    assert clean_style("  آرام \n\x00 و   غمگین \u202e") == "آرام و غمگین" and len(clean_style("x" * 999)) == 200
    for eid in ("edge", "azure", "piper", "sapi", "espeak"):
        assert prepare_inputs(TEXT, "خشن", eng(tmp_path, eid))[1] == ""                          # no style field -> nothing sent, text unchanged
    assert prepare_inputs(TEXT, "خشن", eng(tmp_path, "edge"))[0] == TEXT


# ---- the studio: test button, replay and auto-read all use the same separated structure -----------------------------------------------------
def test_every_studio_entry_point_separates_text_and_style(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from tests.test_app import make_app, pump_until
    from tests.test_tts_studio import FakeEngine, FakePlayer
    from transia.tts.studio import SpeechStudio
    qapp = QApplication.instance() or QApplication([])
    app, *_ = make_app(tmp_path, qapp)
    fe, pl = FakeEngine(), FakePlayer()
    st = SpeechStudio(tmp_path, app.settings, app.secrets, app.profiles, player=pl, engines={"fake": fe})
    st.set_option("enabled", True), st.set_option("engine", "fake"), st.set_option("auto_read", True), st.set_option("skip_duplicates", False)
    st.config.set_engine("fake", "style", "Speak aggressively and rapidly.")
    st.on_translation(SimpleNamespace(translation=TEXT, speaker=None, sentences=[]))
    assert pump_until(lambda: len(fe.calls) == 1)
    st.speak_manual("نمونه")
    assert pump_until(lambda: len(fe.calls) == 2)
    st.replay_last()
    assert pump_until(lambda: len(pl.played) >= 3 or st._current is not None and st._current[0].text == TEXT)   # replay: from the cache, no new synthesis
    assert [c.text for c in fe.calls] == [TEXT, "نمونه"] and {c.style for c in fe.calls} == {"Speak aggressively and rapidly."}
    assert all("aggressively" not in c.text for c in fe.calls)
    st.config.set_engine("fake", "style", "")                      # style off: only the text
    st.speak_manual("بدون لحن")
    assert pump_until(lambda: len(fe.calls) == 3) and fe.calls[-1].style == "" and fe.calls[-1].text == "بدون لحن"
    st.shutdown(), app.shutdown()


def test_switching_engine_does_not_carry_the_instruction_over(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from tests.test_app import make_app
    from transia.tts.studio import SpeechStudio
    qapp = QApplication.instance() or QApplication([])
    app, *_ = make_app(tmp_path, qapp)
    st = SpeechStudio(tmp_path, app.settings, app.secrets, app.profiles)
    st.config.set_engine("gemini", "style", "خشن و تند بخون")
    st.set_option("enabled", True), st.set_option("engine", "edge")
    got = []
    st._submit_sig.connect(got.append)
    st.speak_manual(TEXT)
    assert got and got[0].engine == "edge" and got[0].style == "" and got[0].text == TEXT
    assert st.config.engine("openai")["style"] == ""                                               # per-engine storage: nothing leaks between engines
    app.shutdown()
