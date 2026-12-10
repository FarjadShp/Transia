"""Updatable Gemini / OpenAI speech-model lists: filtering, merging, failures, untrusted data."""
import json
import time

import pytest

from transia.tts import modelcatalog as mc
from transia.tts.base import AuthError, NetworkError, RateLimitError


class Resp:
    def __init__(self, js, status=200):
        self._js, self.status_code, self.content, self.text = js, status, b"x", ""
    def json(self): return self._js


GEMINI_PAGE1 = {"models": [
    {"name": "models/gemini-3.8-flash-tts", "displayName": "Gemini 3.8 Flash TTS", "description": "Speech generation.", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-4.0-pro-tts", "displayName": "Gemini 4 Pro TTS", "description": "New!\x00\u202e evil", "supportedGenerationMethods": ["generateContent", "countTokens"]},
    {"name": "models/gemini-3.8-flash", "displayName": "Text model", "supportedGenerationMethods": ["generateContent"]},                       # not speech
    {"name": "models/gemini-live-2.5-flash-native-audio", "supportedGenerationMethods": ["bidiGenerateContent"]},                              # not generateContent
    {"name": "models/gemini-9-tts-embed", "supportedGenerationMethods": ["embedContent"]},                                                    # tts word but no generateContent
    {"name": "models/../../evil-tts", "supportedGenerationMethods": ["generateContent"]},                                                    # invalid id
    {"name": "models/x tts;rm -rf", "supportedGenerationMethods": ["generateContent"]},
], "nextPageToken": "PAGE2"}
GEMINI_PAGE2 = {"models": [{"name": "models/gemini-4.0-flash-tts-preview", "displayName": "G4 Flash TTS", "supportedGenerationMethods": ["generateContent"]}]}
OPENAI = {"data": [{"id": "gpt-4o-mini-tts"}, {"id": "gpt-4o-mini-tts-2025-12-15"}, {"id": "tts-1"}, {"id": "gpt-5-tts"}, {"id": "gpt-4o"},
                   {"id": "whisper-1"}, {"id": "dall-e-3"}, {"id": "gpt-4o-transcribe"}, {"id": "text-embedding-3-small"}, {"id": "tts-1; rm"}]}


class FakeNet:
    def __init__(self): self.calls, self.pages, self.fail = [], [], None
    def __call__(self, method, url, **kw):
        self.calls.append((url, kw.get("headers")))
        if self.fail:
            raise self.fail
        return Resp(self.pages[min(len(self.calls) - 1, len(self.pages) - 1)])


def cat(tmp_path, fake):
    return mc.ModelCatalog(tmp_path / "tts" / "model_lists.json", request=fake)


def test_before_any_refresh_only_the_builtin_list_exists_and_nothing_is_written(tmp_path):
    c = cat(tmp_path, FakeNet())
    es = c.entries("gemini")
    assert [e.id for e in es][:2] == ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] and {e.status for e in es} == {"builtin"}
    assert c.last_updated("gemini") is None and not (tmp_path / "tts").exists()
    assert {e.id for e in c.entries("openai")} == {"gpt-4o-mini-tts", "tts-1", "tts-1-hd"}


def test_gemini_refresh_keeps_only_real_speech_models_and_follows_pages(tmp_path):
    f = FakeNet()
    f.pages = [GEMINI_PAGE1, GEMINI_PAGE2]
    c = cat(tmp_path, f)
    r = c.refresh("gemini", "GKEY")
    assert r.ok and r.found == 3 and r.added == ["gemini-4.0-flash-tts-preview", "gemini-4.0-pro-tts"]
    assert len(f.calls) == 2 and "pageToken=PAGE2" in f.calls[1][0]
    assert all(h == {"x-goog-api-key": "GKEY"} for _, h in f.calls) and all("GKEY" not in u for u, _ in f.calls)         # key in a header, never in the URL
    ids = {e.id: e for e in c.entries("gemini")}
    assert "gemini-3.8-flash" not in ids and "gemini-9-tts-embed" not in ids and not any("evil" in i or " " in i for i in ids)
    assert ids["gemini-3.8-flash-tts"].status == "supported" and ids["gemini-4.0-pro-tts"].status == "new"
    assert ids["gemini-4.0-flash-tts-preview"].preview and "پیش‌نمایشی" in ids["gemini-4.0-flash-tts-preview"].status_text
    assert ids["gemini-3.8-flash-lite-tts"].status == "gone"                       # was built in, server no longer lists it: kept, flagged
    assert ids["gemini-4.0-pro-tts"].display == "Gemini 4 Pro TTS" and "\x00" not in ids["gemini-4.0-pro-tts"].description and "\u202e" not in ids["gemini-4.0-pro-tts"].description
    assert time.time() - c.last_updated("gemini") < 5


def test_openai_refresh_filters_by_tts_naming_and_never_lists_other_models(tmp_path):
    f = FakeNet()
    f.pages = [OPENAI]
    c = cat(tmp_path, f)
    r = c.refresh("openai", "OKEY")
    assert r.ok and f.calls[0][1] == {"Authorization": "Bearer OKEY"} and f.calls[0][0] == mc.OPENAI_URL
    ids = {e.id: e for e in c.entries("openai")}
    assert set(ids) == {"gpt-4o-mini-tts", "gpt-4o-mini-tts-2025-12-15", "tts-1", "gpt-5-tts", "tts-1-hd"}
    assert ids["gpt-4o-mini-tts"].status == "supported" and ids["gpt-5-tts"].status == "new" and ids["tts-1-hd"].status == "gone"
    assert set(r.added) == {"gpt-4o-mini-tts-2025-12-15", "gpt-5-tts"}


def test_old_models_are_never_removed_by_later_refreshes(tmp_path):
    f = FakeNet()
    f.pages = [{"models": [{"name": "models/gemini-4-tts", "supportedGenerationMethods": ["generateContent"]}]}]
    c = cat(tmp_path, f)
    c.refresh("gemini", "K")
    f.calls.clear()
    f.pages = [{"models": [{"name": "models/gemini-5-tts", "supportedGenerationMethods": ["generateContent"]}]}]
    c.refresh("gemini", "K")
    ids = {e.id: e.status for e in c.entries("gemini")}
    assert ids["gemini-4-tts"] == "gone" and ids["gemini-5-tts"] == "new" and "gemini-3.8-flash-tts" in ids


@pytest.mark.parametrize("exc,word", [(NetworkError("اتصال اینترنت برقرار نشد"), "اینترنت"), (AuthError("کلید API نامعتبر"), "کلید"), (RateLimitError("429"), "429")])
def test_failures_keep_the_previous_list(tmp_path, exc, word):
    f = FakeNet()
    f.pages = [OPENAI]
    c = cat(tmp_path, f)
    c.refresh("openai", "K")
    before = (tmp_path / "tts" / "model_lists.json").read_text(encoding="utf-8")
    f.fail = exc
    r = c.refresh("openai", "K")
    assert not r.ok and word in r.error
    assert (tmp_path / "tts" / "model_lists.json").read_text(encoding="utf-8") == before
    assert any(e.id == "gpt-5-tts" for e in c.entries("openai"))


def test_missing_key_and_bad_responses_do_not_touch_anything(tmp_path):
    f = FakeNet()
    c = cat(tmp_path, f)
    assert not c.refresh("gemini", "").ok and f.calls == []
    assert not c.refresh("azure", "K").ok
    f.pages = ["not a dict", ]
    r = c.refresh("gemini", "K")
    assert r.ok and r.found == 0 and "داخلی" in r.note                                     # empty answer: builtin list is kept, user is told
    assert all(e.status == "gone" or e.status == "builtin" or e.status == "supported" for e in c.entries("gemini"))


def test_damaged_catalog_file_is_ignored(tmp_path):
    path = tmp_path / "tts" / "model_lists.json"
    path.parent.mkdir(parents=True)
    path.write_text("{ not json", encoding="utf-8")
    assert {e.status for e in cat(tmp_path, FakeNet()).entries("openai")} == {"builtin"}
    path.write_text(json.dumps({"openai": {"models": {"../x": {}, "tts-9": {"display": "<b>x</b>" * 100}}, "latest": ["tts-9"], "fetched": 1}}), encoding="utf-8")
    es = {e.id: e for e in cat(tmp_path, FakeNet()).entries("openai")}
    assert "../x" not in es and es["tts-9"].status == "new" and len(es["tts-9"].display) <= 80


def test_speech_page_refresh_flow(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from tests.test_app import make_app, pump_until
    from transia.ui.main_window import MainWindow
    from transia.ui.pages_tts import SpeechPage
    qapp = QApplication.instance() or QApplication([])
    app, *_ = make_app(tmp_path, qapp)
    w = MainWindow(app)
    p = w.page(SpeechPage)
    f = FakeNet()
    f.pages = [GEMINI_PAGE1, GEMINI_PAGE2]
    app.speech.catalog._request = f
    app.secrets.set("tts_gemini", "GKEY")
    p.engine.setCurrentIndex(p.engine.findData("gemini"))
    w.show()
    assert p.b_models.isVisibleTo(p) and "هنوز از سرور دریافت نشده" in p.models_info.text()
    assert p.model.currentText() == "gemini-3.8-flash-tts"
    p.b_models.click()
    assert pump_until(lambda: "مدل گفتاری از سرور دریافت شد" in p.models_info.text(), 5)
    items = [p.model.itemText(i) for i in range(p.model.count())]
    assert "gemini-4.0-pro-tts" in items and "gemini-3.8-flash-lite-tts" in items                      # new added, old kept
    assert p.model.currentText() == "gemini-3.8-flash-tts"                                               # nothing is selected for the user
    assert app.settings.get("tts.gemini_model", "gemini-3.8-flash-tts") == "gemini-3.8-flash-tts"
    assert "آخرین به‌روزرسانی فهرست: 20" in p.models_info.text() and "محدودیت" in p.models_info.text()
    p.model.setCurrentText("gemini-4.0-pro-tts")
    assert "جدید" in p.models_info.text() and "Gemini 4 Pro TTS" in p.models_info.text()
    f.fail = NetworkError("اتصال اینترنت برقرار نشد")
    p.b_models.click()
    assert pump_until(lambda: "ناموفق" in p.models_info.text(), 5) and "فهرست قبلی حفظ شد" in p.models_info.text()
    assert "gemini-4.0-pro-tts" in [p.model.itemText(i) for i in range(p.model.count())]
    p.engine.setCurrentIndex(p.engine.findData("edge"))
    assert not p.b_models.isVisibleTo(p)
    app.shutdown()
