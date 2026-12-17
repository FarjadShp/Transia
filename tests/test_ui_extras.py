"""Model download button, editable original text in the bank, 'ignore' button, ignore-list options and wording."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from tests.test_app import pump_until  # noqa: E402
from tests.test_models import Net  # noqa: E402
from tests.test_ui import IDX, idle, qapp, win  # noqa: E402,F401
from transia.core.profiles import ProfileManager  # noqa: E402
from transia.core.textfilter import build_filter  # noqa: E402
from transia.core.tm import TranslationMemory  # noqa: E402
from transia.engines.errors import NetworkError  # noqa: E402
from transia.ui.pages_a import EnginesPage  # noqa: E402
from transia.ui.pages_c import ProfilesPage  # noqa: E402


# ======================= model download button ==========================================================================
def test_model_refresh_downloads_the_current_list_and_keeps_the_chosen_model(win):
    w, core, _ = win
    w.show_page(EnginesPage)
    p = w.page(EnginesPage)
    p.combo.setCurrentIndex(p.combo.findData("gemini"))
    core.secrets.set("gemini", "KEY-1")
    p.gm_model.setCurrentText("gemini-2.5-flash")
    p.gm_model.lineEdit().editingFinished.emit()
    core._http = Net({"models": [{"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]},
                                 {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                                 {"name": "models/gemini-flash-latest", "supportedGenerationMethods": ["generateContent"]}]})
    combo, btn, status = p._models["gemini"]
    btn.click()
    assert not btn.isEnabled() and "در حال" in btn.text()                                  # busy state
    assert pump_until(lambda: btn.isEnabled(), 5)
    items = [combo.itemText(i) for i in range(combo.count())]
    assert items == ["gemini-flash-latest", "gemini-3.8-flash", "gemini-2.5-flash"] and "3 مدل دریافت شد" in status.text()
    assert combo.currentText() == "gemini-2.5-flash" and core.settings.get("engines.gemini.model") == "gemini-2.5-flash"
    assert core.settings.get("engines.gemini.models") == items and core.settings.get("engines.gemini.models_at")
    assert core._http.calls[0][1]["x-goog-api-key"] == "KEY-1"
    combo.setCurrentIndex(1); combo.activated.emit(1)                                        # choosing from the list saves it
    assert core.settings.get("engines.gemini.model") == "gemini-3.8-flash"


def test_model_list_is_remembered_and_errors_are_shown(win):
    w, core, tmp = win
    w.show_page(EnginesPage)
    p = w.page(EnginesPage)
    p.combo.setCurrentIndex(p.combo.findData("openai"))
    core.secrets.set("openai", "sk-1")
    core._http = Net(NetworkError("اتصال برقرار نشد"))
    combo, btn, status = p._models["openai"]
    btn.click()
    assert pump_until(lambda: btn.isEnabled(), 5)
    assert "ناموفق" in status.text() and status.property("state") == "err" and combo.count() == 0
    core._http = Net({"data": [{"id": "gpt-5.1"}, {"id": "text-embedding-3-small"}]})
    p.oa_model.setCurrentText("typo-model"); p.oa_model.lineEdit().editingFinished.emit()
    btn.click()
    assert pump_until(lambda: "دریافت شد" in status.text(), 5)
    assert [combo.itemText(i) for i in range(combo.count())] == ["gpt-5.1"] and "در فهرست نیست" in status.text()   # warns about the unknown model
    assert combo.currentText() == "typo-model"                                                  # ...but never overwrites what the user typed
    # a new page (e.g. after restart) starts from the saved list, so it works offline
    from transia.ui.pages_a import EnginesPage as E
    fresh = E(core)
    assert [fresh._models["openai"][0].itemText(i) for i in range(fresh._models["openai"][0].count())] == ["gpt-5.1"]


def test_local_server_refresh_uses_the_address_typed_right_now(win):
    w, core, _ = win
    w.show_page(EnginesPage)
    p = w.page(EnginesPage)
    p.combo.setCurrentIndex(p.combo.findData("local_ai"))
    core._http = Net({"data": [{"id": "qwen3:8b"}, {"id": "nomic-embed-text"}]})
    p.la_url.setText("http://127.0.0.1:1234/v1")                                             # typed but not yet 'committed'
    combo, btn, status = p._models["local_ai"]
    btn.click()
    assert pump_until(lambda: btn.isEnabled(), 5)
    assert core._http.calls[0][0] == "http://127.0.0.1:1234/v1/models" and core.settings.get("engines.local_ai.base_url") == "http://127.0.0.1:1234/v1"
    assert [combo.itemText(i) for i in range(combo.count())] == ["qwen3:8b"]


def test_refreshing_models_does_not_reset_the_connection_status(win):
    w, core, _ = win
    core.api_ok, core.api_message = True, "متصل ✓"
    core.settings.set("engines.gemini.models", ["a", "b"], save=False)
    core.settings.set("engines.gemini.models_at", 1.0, save=False)
    assert core.api_ok is True                                                                  # a model list changes nothing about the link
    core.settings.set("engines.gemini.model", "other", save=False)
    assert core.api_ok is None


# ======================= bank: edit the original text ============================================================================
def test_tm_core_update_source(tmp_path):
    tm = TranslationMemory(tmp_path / "t.sqlite")
    tm.put("Wher are you going?", "کجا داری می‌ری؟", "en", "fa", engine="gemini")
    tm.put("Stay here.", "همین‌جا بمون.", "en", "fa")
    old = tm.get("Wher are you going?", "en", "fa")
    for _ in range(3):
        tm.get("wher are you going?", "en", "fa")
    assert tm.update_source(old.hash, "Where are you going?") == "ok"
    new = tm.get("where  are you GOING?", "en", "fa")                                         # found under the corrected text
    assert new and new.source == "Where are you going?" and new.translation == "کجا داری می‌ری؟" and new.hits >= 4
    assert tm.get("Wher are you going?", "en", "fa") is None and tm.count() == 2
    assert tm.update_source(new.hash, "stay HERE.") == "duplicate" and tm.get("Where are you going?", "en", "fa")   # refused, nothing lost
    assert tm.update_source(new.hash, "   ") == "empty" and tm.update_source("nope", "x") == "missing"
    assert tm.update_source(new.hash, "WHERE ARE YOU GOING?") == "ok"                         # same key, only the displayed form changes
    assert tm.search("")[0].source in ("WHERE ARE YOU GOING?", "Stay here.") and tm.count() == 2


def test_tm_page_original_text_is_editable(win):
    w, core, _ = win
    w.show_page(IDX[3])
    p = w.page(IDX[3])
    tm = core.service.write_tm
    tm.put("Wher are you going?", "کجا داری می‌ری؟", "en", "fa")
    tm.put("Stay here.", "همین‌جا بمون.", "en", "fa")
    p.reload_banks(); idle(p)
    assert p.table.item(0, 0).flags() & Qt.ItemFlag.ItemIsEditable and p.table.item(0, 1).flags() & Qt.ItemFlag.ItemIsEditable
    assert not (p.table.item(0, 2).flags() & Qt.ItemFlag.ItemIsEditable)                       # engine / model / date stay read-only
    row = next(r for r in range(p.table.rowCount()) if p.table.item(r, 0).text() == "Wher are you going?")
    p.table.item(row, 0).setText("Where are you going?")
    idle(p)
    assert tm.get("Where are you going?", "en", "fa") is not None and "ویرایش شد" in p.msg.text()
    row = next(r for r in range(p.table.rowCount()) if p.table.item(r, 0).text() == "Where are you going?")
    p.table.item(row, 0).setText("Stay here.")                                                # collides with an existing sentence
    idle(p)
    assert "از قبل" in p.msg.text() and tm.count() == 2
    assert sorted(p.table.item(r, 0).text() for r in range(p.table.rowCount())) == ["Stay here.", "Where are you going?"]   # shown as stored
    row = next(r for r in range(p.table.rowCount()) if p.table.item(r, 0).text() == "Stay here.")
    p.table.item(row, 0).setText("  ")
    idle(p)
    assert "خالی" in p.msg.text() and tm.count() == 2


# ======================= bank: send to the ignore list =============================================================================
def pick(p, *texts):
    p.table.clearSelection()
    for r in range(p.table.rowCount()):
        if p.table.item(r, 0).text() in texts:
            for c in range(p.table.columnCount()):
                p.table.item(r, c).setSelected(True)


def test_ignore_button_moves_texts_to_the_ignore_list_and_out_of_the_bank(win):
    w, core, _ = win
    core.create_profile("Zelda")
    w.show_page(IDX[3])
    p = w.page(IDX[3])
    tm = core.service.write_tm
    long = ("very long sentence " * 20).strip()
    for src, tr in (("SKIP", "رد کردن"), ("Auto, save now", "ذخیره"), ("Where are you going?", "کجا؟"), (long, "طولانی")):
        tm.put(src, tr, "en", "fa")
    p.reload_banks(); idle(p)
    p._ignore_selected()
    assert "انتخاب کنید" in p.msg.text()                                                     # nothing selected
    pick(p, "SKIP", "Auto, save now", long)
    p._ignore_selected(); idle(p)
    assert sorted(core.profiles.ignore_words("Zelda")) == ["Auto, save now", "SKIP"]               # a phrase with a comma stays ONE phrase
    assert "2 مورد" in p.msg.text() and "Zelda" in p.msg.text() and "1 مورد اضافه نشد" in p.msg.text()
    assert tm.get("SKIP", "en", "fa") is None and tm.get("Auto, save now", "en", "fa") is None
    assert tm.get("Where are you going?", "en", "fa") and tm.get(long, "en", "fa")              # untouched / too long to add: kept
    assert core._filter_text("Hello there friend\nSKIP") == "Hello there friend"                # takes effect for live text at once
    pick(p, "Where are you going?")
    p._ignore_selected(); idle(p)
    assert "Where are you going?" in core.profiles.ignore_words("Zelda")


def test_ignore_button_uses_the_profile_that_owns_the_shown_bank(win):
    w, core, _ = win
    core.create_profile("Zelda", activate=False)
    core.create_profile("Mario")                                                                # Mario is active
    core.banks.open("Zelda").put("MENU", "منو", "en", "fa")
    core.banks.open("").put("LOG", "گزارش", "en", "fa")
    w.show_page(IDX[3])
    p = w.page(IDX[3])
    p.reload_banks(); idle(p)
    p.bank.setCurrentIndex(p.bank.findData("zelda")); idle(p)
    pick(p, "MENU")
    p._ignore_selected(); idle(p)
    assert core.profiles.ignore_words("Zelda") == ["MENU"] and core.profiles.ignore_words("Mario") == []
    p.bank.setCurrentIndex(p.bank.findData("")); idle(p)                                         # the shared bank -> default profile
    pick(p, "LOG")
    p._ignore_selected(); idle(p)
    assert core.profiles.ignore_words("") == ["LOG"]


def test_ignore_phrases_core(tmp_path):
    from tests.test_profiles import rig
    *_, pm = rig(tmp_path)
    ok, bad = pm.add_ignore_phrases(["A, b", "  spaced   out ", "", "x" * 201, "a, B"])
    assert ok == ["A, b", "spaced out", "a, B"] and len(bad) == 2 and pm.ignore_words() == ["A, b", "spaced out"]   # case-insensitive duplicate
    assert pm.ignore_options() == (True, False)
    pm.set_ignore_option("inline", False)
    pm.set_ignore_option("case", True)
    assert pm.ignore_options() == (False, True)
    pm.create("Zelda")
    assert pm.ignore_options("Zelda") == (True, False)                                           # per profile


# ======================= ignore-list behaviour & options ===========================================================================
def test_inline_mode_removes_the_word_in_the_middle_of_a_sentence():
    f = build_filter(["Auto"])
    assert f("Press Auto to continue") == "Press to continue" and f("Auto") == ""
    assert f("Press AUTO, then wait") == "Press then wait"


def test_line_only_mode_never_touches_dialogue():
    f = build_filter(["Auto", "Skip"], inline=False)
    assert f("Press auto to continue") == "Press auto to continue"                              # inside a sentence: kept
    assert f("Hello\nAUTO\nSkip") == "Hello"                                                   # whole-line labels: dropped
    assert f("[Skip]") == "" and f("  skip  ") == "" and f("Don't skip it") == "Don't skip it"


def test_case_sensitive_mode_only_removes_the_exact_spelling():
    f = build_filter(["SKIP"], case_sensitive=True)
    assert f("Hello\nSKIP") == "Hello" and f("Do not skip it") == "Do not skip it" and f("Skip it") == "Skip it"
    assert build_filter(["SKIP"])("Do not skip it") == "Do not it"                               # default: case-insensitive
    both = build_filter(["Auto"], inline=False, case_sensitive=True)
    assert both("Auto") == "" and both("auto") == "auto"


def test_any_language_is_supported():
    assert build_filter(["رد کردن"])("سلام رد کردن دوست") == "سلام دوست"
    assert build_filter(["رد  کردن"])("سلام رد کردن دوست") == "سلام دوست"                         # spacing is flexible
    assert build_filter(["كلمه"])("این یک کلمه است") == "این یک است"                             # Arabic yeh/kaf typed by the user match Persian text
    assert build_filter(["ساختن"])("ساختن") == "" and build_filter(["كلمه"])("کلمه") == ""
    assert build_filter(["スキップ"])("こんにちはスキップです") == "こんにちはです"                      # no spaces in Japanese: no word-boundary demanded
    assert build_filter(["Пропустить"])("Привет Пропустить мир") == "Привет мир"
    assert build_filter(["[Skip]"])("Hello [Skip] there") == "Hello there"                       # punctuation inside the phrase is fine
    assert build_filter(["log"])("Catalog and logo") == "Catalog and logo"                       # whole words only (where words exist)


def test_profiles_page_options_and_wording(win):
    w, core, _ = win
    w.show_page(ProfilesPage)
    p = w.page(ProfilesPage)
    core.create_profile("Zelda")
    p.refresh(); p.list.setCurrentRow(1)
    assert p.opt_inline.isChecked() and not p.opt_case.isChecked()                              # defaults
    p.word_in.setText("Auto")
    p._add_words()
    core.profiles.set_active("Zelda")
    assert core._filter_text("Press Auto now") == "Press now"
    p.opt_inline.setChecked(False)
    assert core.profiles.ignore_options("Zelda") == (False, False)
    assert core._filter_text("Press Auto now") == "Press Auto now" and core._filter_text("Auto") == ""   # applied live, no restart
    p.opt_case.setChecked(True)
    assert core._filter_text("auto") == "auto"
    p.list.setCurrentRow(0)                                                                      # another profile shows ITS options
    assert p.opt_inline.isChecked() and not p.opt_case.isChecked()
    p.list.setCurrentRow(1)
    assert not p.opt_inline.isChecked() and p.opt_case.isChecked()
    texts = " ".join(l.text() for l in p.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel))
    assert "انگلیسی" not in texts and "از رابط کاربری بازی (مثل SKIP یا AUTO)" in texts          # not tied to one language
    assert "هر بار چند مورد را با ویرگول یا خط جدید جدا کنید" in texts and "پروفایل انتخاب‌شده" in texts
