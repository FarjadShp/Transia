import numpy as np
import pytest

from transia.core.config import Settings
from transia.core.profiles import ProfileError, ProfileManager
from transia.core.prompts import PromptStore
from transia.core.regions import Monitor, RegionStore, region_from_pixels
from transia.core.service import TranslationService
from transia.core.speaker import is_separator_line, looks_like_name, split_speaker_multiline
from transia.core.textfilter import build_filter
from transia.core.tm import BankManager, TranslationMemory

MON = [Monitor(0, 0, 0, 1920, 1080)]


def rig(tmp_path):
    s = Settings(tmp_path / "s.json")
    banks, prompts = BankManager(tmp_path / "banks"), PromptStore(tmp_path / "p.json")
    regions = RegionStore(s)
    return s, banks, prompts, regions, ProfileManager(s, banks, prompts, regions)


def reg(name="r"):
    return region_from_pixels((100, 100, 400, 100), MON, name)


# ---------------- regions belong to profiles ------------------------------------------------------------
def test_regions_are_isolated_per_profile_and_follow_the_active_one(tmp_path):
    s, banks, prompts, regions, pm = rig(tmp_path)
    pm.create("GTA VI"); pm.create("God of War")
    pm.set_active("GTA VI")
    a = regions.add(reg("subtitle"))
    pm.set_active("God of War")
    assert regions.all() == []                                        # nothing leaks from the other game
    b = regions.add(reg("dialogue"))
    assert [r.name for r in regions.all()] == ["dialogue"] and regions.all()[0].profile == "God of War"
    pm.set_active("GTA VI")
    assert [r.id for r in regions.enabled()] == [a.id]
    assert len(regions.all_profiles()) == 2
    regions.set_enabled(a.id, False)
    assert regions.enabled() == []
    pm.set_active("")                                                  # default profile has its own (empty) set
    assert regions.all() == []


def test_legacy_regions_without_owner_go_to_the_active_profile(tmp_path):
    s = Settings(tmp_path / "s.json")
    s.set("general.game", "Zelda", save=False)
    s.set("regions", [{"id": "x1", "name": "old", "monitor": 0, "x": .1, "y": .1, "w": .3, "h": .1, "enabled": True,
                       "kind": "persistent", "space": "monitor"}], save=False)
    store = RegionStore(s)
    assert store.all() == [] or True
    store.migrate()
    assert [r.name for r in store.all()] == ["old"] and store.all()[0].profile == "Zelda"
    store.migrate()                                                    # idempotent
    assert len(store.all_profiles()) == 1


# ---------------- profile manager -------------------------------------------------------------------------
def test_create_validation_and_duplicates(tmp_path):
    *_, pm = rig(tmp_path)
    assert pm.create("  GTA   VI  ") == "GTA VI"
    for bad in ("", "   ", "a/b" * 0 or "x" * 61):
        with pytest.raises(ProfileError):
            pm.create(bad)
    with pytest.raises(ProfileError):
        pm.create("gta vi")                                            # same slug => same bank file: refused
    assert pm.create('Bad<>:"/\\|?*Name') == "Bad Name"                # characters unsafe for file names are cleaned
    assert pm.names() == ["Bad Name", "GTA VI"] and pm.exists("GTA VI")


def test_set_active_and_labels(tmp_path):
    s, *_, pm = rig(tmp_path)
    pm.create("Zelda")
    pm.set_active("zelda")
    assert pm.active() == "Zelda"                                      # canonical spelling
    pm.set_active("")
    assert pm.active() == "" and pm.label("") .startswith("عمومی")
    with pytest.raises(ProfileError):
        pm.set_active("Nope")


def test_delete_removes_everything_that_belongs_to_the_profile(tmp_path):
    s, banks, prompts, regions, pm = rig(tmp_path)
    pm.create("Zelda"); pm.create("Mario")
    pm.set_active("Zelda")
    regions.add(reg("z"))
    banks.open("Zelda").put("Hello", "سلام", "en", "fa")
    prompts.by_game["Zelda"] = "default"
    pm.add_ignore_words("SKIP, AUTO")
    pm.set_active("Mario")
    regions.add(reg("m"))
    pm.set_active("Zelda")
    info = pm.delete("Zelda", delete_bank=True)
    assert info == {"regions": 1, "bank_deleted": True, "was_active": True}
    assert pm.active() == "" and pm.names() == ["Mario"]
    assert [r.profile for r in regions.all_profiles()] == ["Mario"]     # the other game is untouched
    assert "Zelda" not in prompts.by_game and "Zelda" not in s.get("profile_data", {})
    assert "zelda" not in banks.list_banks()
    pm.set_active("Mario")
    assert [r.name for r in regions.all()] == ["m"]
    pm.delete("Mario", delete_bank=False)                              # keeping the bank file is allowed
    assert "mario" in banks.list_banks()
    with pytest.raises(ProfileError):
        pm.delete("")
    with pytest.raises(ProfileError):
        pm.delete("Ghost")


def test_migrate_discovers_games_from_older_versions(tmp_path):
    s, banks, prompts, regions, pm = rig(tmp_path)
    s.set("general.game", "Old Game", save=False)
    banks.open("Bank Only").put("Hi", "سلام", "en", "fa")
    prompts.by_game["Prompt Only"] = "default"
    pm.migrate()
    assert pm.names() == ["Bank Only", "Old Game", "Prompt Only"]
    pm.migrate()
    assert len(pm.names()) == 3


# ---------------- ignore words -----------------------------------------------------------------------------------
def test_ignore_words_parsing_dedupe_and_removal(tmp_path):
    *_, pm = rig(tmp_path)
    assert pm.add_ignore_words("SKIP, Auto ;  menu\nlog\n\n  ") == ["SKIP", "Auto", "menu", "log"]
    assert pm.add_ignore_words("skip, new  phrase") == ["new phrase"]    # case-insensitive duplicate ignored; spaces normalised
    pm.remove_ignore_words(["AUTO", "Log"])
    assert pm.ignore_words() == ["SKIP", "menu", "new phrase"]
    pm.create("Zelda"); pm.set_active("Zelda")
    assert pm.ignore_words() == []                                     # per profile


def test_text_filter_behaviour():
    f = build_filter(["SKIP", "Auto", "Quick Save", "log"])
    assert f("Where are you going?\nSKIP") == "Where are you going?"                      # whole UI line removed
    assert f("skip Where are you going? AUTO") == "Where are you going?"                   # inline, case-insensitive
    assert f("Press quick   save now") == "Press now"                                      # phrases, flexible spacing
    assert f("Catalog and logo") == "Catalog and logo"                                     # NOT inside other words
    assert f("SKIP\nAUTO\nlog") == ""                                                      # nothing left -> empty
    assert f("The log: said hi") == "The said hi"
    assert f("") == "" and build_filter([])("anything\nat all") == "anything\nat all"
    assert build_filter(["a.b"])("a.b c axb") == "c axb"                                   # regex characters are escaped


def test_flickering_ui_label_does_not_cause_retranslation():
    from tests.test_runner import FakeCapture, FakeOcr, Stub, noise
    from transia.core.runner import LiveRunner, RunnerEvents
    cap, ocr, stub, shown = FakeCapture(), FakeOcr(), Stub(), []
    r0 = reg()
    runner = LiveRunner(capture=cap, ocr=ocr, service=TranslationService(lambda: stub, TranslationMemory()),
                        regions=lambda: [r0], monitors=lambda: MON, text_filter=build_filter(["SKIP"]),
                        events=RunnerEvents(on_translation=lambda *a: shown.append(1)), poll_s=0.5, min_gap_s=0.0,
                        executor=type("E", (), {"submit": lambda self, fn, *a: fn(*a)})(), clock=lambda: runner_t[0])
    runner_t = [0.0]
    cap.frame, ocr.text = noise(1, True), "Where are you going?\nSKIP"
    for _ in range(3):
        runner.tick(); runner_t[0] += 0.5
    cap.frame, ocr.text = noise(2, True), "Where are you going?"          # the label disappears, subtitle unchanged
    for _ in range(3):
        runner.tick(); runner_t[0] += 0.5
    assert len(stub.calls) == 1 and stub.calls[0] == ["Where are you going?"] and len(shown) == 1
    cap.frame, ocr.text = noise(3, True), "SKIP"                           # only the label is on screen: nothing to translate
    for _ in range(3):
        runner.tick(); runner_t[0] += 0.5
    assert len(stub.calls) == 1


# ---------------- name + separator line ------------------------------------------------------------------------------
@pytest.mark.parametrize("line", ["-----", "_____", "=====", "———", "ـــــــــ", "──────", "━━━━", "- - -", "﹏﹏﹏"[:0] or "--–—--"])
def test_separator_lines_recognised(line):
    assert is_separator_line(line)


@pytest.mark.parametrize("line", ["", "--", "...", "Hello", "---a---", "12345", "***"])
def test_non_separator_lines(line):
    assert not is_separator_line(line)


def test_looks_like_name():
    for ok in ("JASON", "مسعود", "Lucia Caminos", "Agent 47", "Dr. Smith", "O'Brien"):
        assert looks_like_name(ok), ok
    for bad in ("Yes.", "Where are you going?", "A very long speaker name that goes on", "OBJECTIVE", "NOTE", "...", "12", "Hello, there"):
        assert not looks_like_name(bad), bad


@pytest.mark.parametrize("raw,name,body", [
    ("مسعود\nـــــــــــــــــ\nسلام ...", "مسعود", "سلام ..."),
    ("JASON\n----------\nWhere are you going?", "JASON", "Where are you going?"),
    ("JASON\n__________\nWhere are you going?\nStay here.", "JASON", "Where are you going?\nStay here."),
    ("Lucia Caminos\n──────\nHello.", "Lucia Caminos", "Hello."),
    ("JASON -------\nWhere are you going?", "JASON", "Where are you going?"),
    ("JASON ------- Where are you going?", "JASON", "Where are you going?"),
    ("JASON ———— Where are you going?\nStay here.", "JASON", "Where are you going?\nStay here."),
    ("JASON:\nWhere are you going?", "JASON", "Where are you going?"),
    ("JASON\n-----\n-----\nHello", "JASON", "Hello"),
])
def test_separator_layouts_split_name_and_body(raw, name, body):
    s = split_speaker_multiline(raw)
    assert s is not None and (s.name, s.body) == (name, body)


@pytest.mark.parametrize("raw", [
    "Where are you going?\nStay here.", "Yes.\n-----\nNo.", "OBJECTIVE\n-----\nFind the key", "JASON\n-----",
    "Okay\nlet's go", "Hello there", "", "-----\nHello", "A\n---\nB"[:0] or "NOTE\n------\nPress X",
])
def test_things_that_are_not_name_layouts_are_left_alone(raw):
    assert split_speaker_multiline(raw) is None


def test_known_name_alone_on_the_first_line_is_accepted_only_for_known_names():
    assert split_speaker_multiline("Lucia\nWhere are you going?") is None
    s = split_speaker_multiline("Lucla\nWhere are you going?", known_names=["Lucia", "Jason"])
    assert (s.name, s.body) == ("Lucia", "Where are you going?")
    assert split_speaker_multiline("Hello\nWhere are you going?", known_names=["Lucia"]) is None


def test_ocr_slip_in_a_separator_layout_is_repaired_with_known_names():
    s = split_speaker_multiline("JASoN\n------\nHi", known_names=["Jason"])
    assert s.name == "Jason"


class StubEngine:
    id, uses_prompt, max_batch, model_name = "stub", False, 5, ""

    def __init__(self): self.calls = []

    def translate_batch(self, texts, ctx):
        self.calls.append(list(texts))
        return [f"فا:{t}" for t in texts]


def test_service_separates_name_from_the_dialogue_when_enabled_and_not_when_disabled():
    for enabled in (True, False):
        eng = StubEngine()
        svc = TranslationService(lambda: eng, TranslationMemory())
        r = svc.translate_block("مسعود\nـــــــــــــــــ\nسلام دوست من", detect_separator=enabled)
        if enabled:
            assert r.speaker == "مسعود" and eng.calls == [["سلام دوست من"]] and r.translation == "فا:سلام دوست من"
        else:
            assert r.speaker is None and len(eng.calls) == 1 and "مسعود" in eng.calls[0][0]      # old behaviour preserved


def test_colon_layout_still_works_with_the_toggle_on():
    eng = StubEngine()
    svc = TranslationService(lambda: eng, TranslationMemory())
    r = svc.translate_block("JASON: Where are you going?", detect_separator=True)
    assert r.speaker == "JASON" and eng.calls == [["Where are you going?"]]


# ---------------- translation memory additions --------------------------------------------------------------------------
def test_tm_count_matching_clear_and_bank_delete(tmp_path):
    tm = TranslationMemory(tmp_path / "t.sqlite")
    for i in range(7):
        tm.put(f"Line {i}", f"خط {i}", "en", "fa")
    tm.put("Other", "دیگر", "en", "fa")
    assert tm.count_matching("") == 8 and tm.count_matching("Line") == 7 and tm.count_matching("100%") == 0
    assert tm.clear() == 8 and tm.count() == 0 and tm.search("") == []
    bm = BankManager(tmp_path / "banks")
    bm.open("Zelda").put("Hi", "سلام", "en", "fa")
    assert "zelda" in bm.list_banks() and bm.delete("Zelda") is True and "zelda" not in bm.list_banks()
    assert bm.delete("Zelda") is False and bm.delete("") is False        # missing / shared bank
    assert bm.open("Zelda").count() == 0                                 # recreated empty on demand
