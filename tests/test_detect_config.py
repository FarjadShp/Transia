import json

import numpy as np

from transia.core.change_detect import RegionChangeGate, changed_blocks, edit_distance, similarity, text_changed, thumbnail
from transia.core.config import DEFAULTS, Settings
from transia.core.secrets import SecretStore


def frame(seed=0, h=120, w=400, text=False):
    rng = np.random.default_rng(seed)
    f = (rng.random((h, w, 3)) * 40 + 60).astype(np.uint8)
    if text:
        f[50:70, 40:360] = 255
    return f


def test_edit_distance_and_text_changed():
    assert edit_distance("kitten", "sitting") == 3 and edit_distance("", "abc") == 3
    assert not text_changed("Where are you going?", "where  are you going?")
    assert not text_changed("Where are you going?", "Where are you goinq?")        # 1-char OCR flicker
    assert text_changed("Where are you going?", "I'm coming with you.")
    assert text_changed("", "Hi there") and text_changed("Hi there", "")
    assert text_changed("No.", "Go!")


def test_thumbnail_handles_sizes_and_channels():
    for shape in [(10, 10), (50, 300, 3), (300, 50, 4), (1080, 1920, 3), (1, 1)]:
        assert thumbnail(np.zeros(shape, np.uint8)).shape == (48, 96)


def test_similarity_bounds():
    a = thumbnail(frame(1))
    assert similarity(a, a) == 1.0 and similarity(a, thumbnail(frame(1, text=True))) < 0.99


def test_gate_waits_for_stability_then_ocrs_once_then_skips():
    g = RegionChangeGate()
    base = frame(1)
    assert g.decide(base) == "wait"                            # first frame: no baseline
    assert g.decide(base) == "ocr"                             # stable and never read
    g.mark_ocr_done(base)
    assert g.decide(base) == "skip"                            # unchanged -> zero OCR cost
    changed = frame(1, text=True)
    assert g.decide(changed) == "wait"                         # picture moving
    assert g.decide(changed) == "ocr"                          # settled on new content
    g.mark_ocr_done(changed)
    assert g.decide(changed) == "skip"


def test_gate_ignores_tiny_noise_and_resets_on_region_change():
    g = RegionChangeGate()
    base = frame(2, text=True)
    g.decide(base); g.decide(base); g.mark_ocr_done(base)
    noisy = np.clip(base.astype(int) + np.random.default_rng(5).integers(-2, 3, base.shape), 0, 255).astype(np.uint8)
    assert g.decide(noisy) == "skip"
    g.reset()
    assert g.decide(base) == "wait"
    assert g.decide(frame(3, h=60, w=200)) == "wait"           # new size after reset must not crash


def test_settings_defaults_roundtrip_and_live_listener(tmp_path):
    p = tmp_path / "s.json"
    s = Settings(p)
    seen = []
    s.on_change(seen.append)
    assert s.get("style.font") == "Vazirmatn" and s.get("nope.x", 5) == 5
    s.set("style.outline.width", 5)
    assert seen == ["style.outline.width"]
    assert Settings(p).get("style.outline.width") == 5
    assert Settings(p).get("style.outline.enabled") is True      # untouched defaults retained


def test_settings_upgrade_adds_new_defaults_and_keeps_user_values(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"style": {"size": 40}, "speakers": {"colors": {"Jason": "#fff"}}}), encoding="utf-8")
    s = Settings(p)
    assert s.get("style.size") == 40 and s.get("style.font") == "Vazirmatn"
    assert s.get("speakers.colors") == {"Jason": "#fff"} and s.get("hotkeys.pause")


def test_settings_corrupt_file_is_backed_up(tmp_path):
    p = tmp_path / "s.json"
    p.write_text("{oops", encoding="utf-8")
    s = Settings(p)
    assert s.data["general"] == DEFAULTS["general"] and list(tmp_path.glob("s.corrupt-*"))


def test_defaults_not_shared_between_instances(tmp_path):
    a, b = Settings(tmp_path / "a.json"), Settings(tmp_path / "b.json")
    a.set("style.size", 99, save=False)
    assert b.get("style.size") == DEFAULTS["style"]["size"] and DEFAULTS["style"]["size"] != 99


def test_secret_store_roundtrip_not_plaintext_in_settings(tmp_path):
    st = SecretStore(tmp_path / "sec.json")
    assert st.get("gemini") == ""
    st.set("gemini", "AIza-secret-123")
    assert SecretStore(tmp_path / "sec.json").get("gemini") == "AIza-secret-123"
    st.set("gemini", "")
    assert st.get("gemini") == ""
    st2 = SecretStore(tmp_path / "bad.json")
    (tmp_path / "bad.json").write_text("garbage", encoding="utf-8")
    assert st2.get("x") == ""


def test_gate_sees_short_text_in_a_huge_empty_region():
    """A global mean-difference would miss this (text = ~0.5% of the pixels)."""
    blank = np.full((300, 1900, 3), 40, np.uint8)
    with_text = blank.copy()
    with_text[140:160, 900:1000] = 255
    assert changed_blocks(thumbnail(blank), thumbnail(with_text)) >= 3
    g = RegionChangeGate()
    g.decide(blank); assert g.decide(blank) == "ocr"; g.mark_ocr_done(blank)
    assert g.decide(blank) == "skip"
    assert g.decide(with_text) == "wait" and g.decide(with_text) == "ocr"


def test_gate_does_not_wait_forever_on_a_moving_background():
    g = RegionChangeGate(max_wait=3)
    rng = np.random.default_rng(0)
    decisions = [g.decide((rng.random((120, 400, 3)) * 255).astype(np.uint8)) for _ in range(12)]
    assert "ocr" in decisions and decisions.count("wait") >= 3
