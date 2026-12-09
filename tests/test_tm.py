import json
import sqlite3

import pytest

from transia.core.tm import BankManager, TMError, TranslationMemory


def make():
    return TranslationMemory(":memory:")


def test_put_get_and_dedupe_by_normalization():
    tm = make()
    assert tm.put("Where are you going?", "کجا می‌ری؟", "en", "fa", engine="gemini", model="m")
    assert tm.get("  where ARE you   going?", "en", "fa").translation == "کجا می‌ری؟"
    assert tm.put("WHERE are you going?", "کجا میری؟", "en", "fa", engine="gemini") is True   # updated
    assert tm.count() == 1


def test_identical_put_is_noop_and_empty_rejected():
    tm = make()
    tm.put("Hi", "سلام", "en", "fa")
    assert tm.put("Hi", "سلام", "en", "fa") is False
    assert tm.put("", "x", "en", "fa") is False and tm.put("x", "  ", "en", "fa") is False


def test_manual_edit_is_protected_from_engines():
    tm = make()
    tm.put("Hi", "درود", "en", "fa", engine="gemini")
    h = tm.get("Hi", "en", "fa").hash
    assert tm.update_translation(h, "سلام!")
    assert tm.put("Hi", "ماشینی", "en", "fa", engine="openai") is False
    e = tm.get("Hi", "en", "fa")
    assert e.translation == "سلام!" and e.manual and e.engine == "manual"


def test_hits_search_delete():
    tm = make()
    tm.put("Hello world", "سلام دنیا", "en", "fa")
    tm.put("100% sure_thing", "مطمئن", "en", "fa")
    tm.get("Hello world", "en", "fa")
    assert tm.search("")[0].hits in (0, 1)
    assert [e.source for e in tm.search("100%")] == ["100% sure_thing"]      # LIKE wildcards escaped
    assert tm.search("دنیا")[0].source == "Hello world"
    h = tm.get("Hello world", "en", "fa", count_hit=False).hash
    assert tm.delete(h) and not tm.delete(h) and tm.count() == 1


def test_json_roundtrip_and_import_dedupes(tmp_path):
    a, b = make(), make()
    a.put("One", "یک", "en", "fa", engine="g")
    a.put("Two", "دو", "en", "fa", engine="g")
    f = tmp_path / "bank.json"
    assert a.export_json(f) == 2
    b.put("one", "یک (قدیمی)", "en", "fa")                     # same text, different spacing/case
    st = b.import_file(f)
    assert (st.added, st.skipped) == (1, 1) and b.count() == 2
    assert b.import_file(f).added == 0                          # idempotent
    assert b.get("One", "en", "fa").translation == "یک (قدیمی)"  # existing kept by default


def test_import_prefers_manual_and_newer(tmp_path):
    a, b = make(), make()
    a.put("Boss", "رئیس", "en", "fa", manual=True)
    f = tmp_path / "x.json"
    a.export_json(f)
    b.put("Boss", "باس", "en", "fa", engine="g")
    assert b.import_file(f).updated == 1
    assert b.get("Boss", "en", "fa").translation == "رئیس"


def test_sqlite_export_import(tmp_path):
    a, b = make(), make()
    a.put("Fire", "آتش", "en", "fa")
    f = tmp_path / "bank.sqlite"
    a.export_sqlite(f)
    assert b.import_file(f).added == 1 and b.get("fire", "en", "fa").translation == "آتش"


def test_import_never_trusts_foreign_hash(tmp_path):
    f = tmp_path / "evil.json"
    f.write_text(json.dumps({"format": "transia-tm", "version": 1, "entries": [
        {"hash": "deadbeef", "source": "Real text", "translation": "متن", "src_lang": "en", "tgt_lang": "fa"},
        {"source": "", "translation": "x", "src_lang": "en", "tgt_lang": "fa"},
        {"nothing": 1}, "garbage"]}), encoding="utf-8")
    tm = make()
    st = tm.import_file(f)
    assert st.added == 1 and st.invalid == 3
    assert tm.get("real text", "en", "fa").translation == "متن"      # lookup works => hash recomputed


@pytest.mark.parametrize("content", ["not json", json.dumps([1, 2]), json.dumps({"format": "other"}),
                                     json.dumps({"format": "transia-tm", "version": 99, "entries": []})])
def test_bad_files_raise_clean_error_and_change_nothing(tmp_path, content):
    f = tmp_path / "bad.json"
    f.write_text(content, encoding="utf-8")
    tm = make()
    tm.put("keep", "نگه", "en", "fa")
    with pytest.raises(TMError):
        tm.import_file(f)
    assert tm.count() == 1


def test_corrupt_sqlite_import(tmp_path):
    f = tmp_path / "bad.sqlite"
    f.write_bytes(b"SQLite format 3\x00" + b"\x00" * 100)
    with pytest.raises(TMError):
        make().import_file(f)
    with pytest.raises(TMError):
        make().import_file(tmp_path / "missing.json")


def test_persistence_and_bank_manager(tmp_path):
    bm = BankManager(tmp_path / "banks")
    g = bm.open("GTA VI")
    g.put("Hi", "سلام", "en", "fa")
    bm.close_all()
    assert BankManager(tmp_path / "banks").open("gta vi").get("Hi", "en", "fa").translation == "سلام"
    assert "gta-vi" in BankManager(tmp_path / "banks").list_banks()
    assert BankManager.slug("") == "_global" and BankManager.slug("../../etc") == "etc"


def test_concurrent_puts(tmp_path):
    import threading
    tm = TranslationMemory(tmp_path / "t.sqlite")
    def work(n):
        for i in range(50):
            tm.put(f"line {i}", f"خط {i}", "en", "fa")
    ts = [threading.Thread(target=work, args=(n,)) for n in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert tm.count() == 50
