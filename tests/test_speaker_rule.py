"""Speaker names: colon form (existing, must be unchanged) and the OCR-tolerant 'name / rule / dialogue' form."""
import pytest

from tests.test_service import Stub, svc
from transia.core.speaker import split_speaker, split_speaker_multiline
from transia.core.speaker_rule import is_noisy_rule, normalize_separator_layout, split_speaker_rule
from transia.core.textfilter import build_filter

TAT = "ـ" * 50


def full(text, detect=True, known=None):
    """What the translation service decides for a raw OCR text."""
    s, _ = svc(Stub())
    r = s.translate_block(text, detect_separator=detect, known_speakers=known)
    return r.speaker, [x.source for x in r.sentences]


# ---- the colon form: identical to before ------------------------------------------------------------------------
@pytest.mark.parametrize("text,name,body", [("مسعود: چطوری...", "مسعود", "چطوری..."), ("JASON: Where are you going?", "JASON", "Where are you going?"),
                                            ("Mary Jane: Run!", "Mary Jane", "Run!"), ("مسعود： سلام", "مسعود", "سلام")])
def test_colon_detection_is_unchanged(text, name, body):
    s = split_speaker(text)
    assert (s.name, s.body) == (name, body)
    assert split_speaker_rule(text) is None                         # the new path never touches the colon form
    sp, sent = full(text)
    assert sp == name and sent == [body]


def test_colon_still_wins_and_stopwords_still_block():
    assert full("NOTE: press X to jump")[0] is None
    assert full("مسعود: چطوری؟")[0] == "مسعود" and full("مسعود: چطوری؟", detect=False)[0] == "مسعود"


# ---- the requested rule layouts -----------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,name,body", [
    (f"محمود\n\n{TAT}\n\nسلام...", "محمود", "سلام..."),                         # the example from the report
    (f"محمود\n{TAT}\nسلام، حالت چطوره؟", "محمود", "سلام، حالت چطوره؟"),
    ("JASON\n----------------\nWhere are you going?", "JASON", "Where are you going?"),
    ("Mary Jane\n________________\nHello there!", "Mary Jane", "Hello there!"),
    ("علی رضا\n══════════\nبرو", "علی رضا", "برو"),
    ("Anna\n\u2014\u2014\u2014\u2014\u2014\u2014\u2014\u2014\nHi", "Anna", "Hi"),
    (f"محمود  \n   {TAT}   \n  سلام", "محمود", "سلام"),                           # OCR padding
    (f"محمود ـــــــــــــــ\nسلام", "محمود", "سلام"),                              # rule on the same line
])
def test_clean_rule_layouts_give_name_and_body(raw, name, body):
    sp, sent = full(raw)
    assert sp == name and sent == [body]


@pytest.mark.parametrize("rule", ["ـــــ.ـــ ـــ ـ ـــ", "ــــــا ـــــــ", "_ _ _ _ _ . _ _", "ـــــ٠ـــــ", "ـــــــ|ـــــــ", "―――――― ‒‒", "-- - -- - --- .",
                                  "ـ ـ ـ ـ ـ ـ ـ ـ", "ــــــ ,,ـــــ ـــــ", "~~~~~~~~~~ ·"])
def test_noisy_ocr_renderings_of_the_rule_are_accepted(rule):
    assert is_noisy_rule(rule)
    sp, sent = full(f"محمود\n{rule}\nسلام")
    assert sp == "محمود" and sent == ["سلام"], rule


@pytest.mark.parametrize("name", ["محمود،", "محمود .", "• محمود", "Jason |", "محمود:"])
def test_junk_around_the_name_is_trimmed(name):
    sp, sent = full(f"{name}\n{TAT}\nسلام")
    assert sp in ("محمود", "Jason") and sent == ["سلام"]


# ---- must NOT be treated as a name ---------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "Where are you going?\n----------\nI do not know",                                   # first line is a sentence
    "The long road to the old castle is dark\n-----------\nok",                         # too long for a name
    "Hello\n...\nWorld",                                                                  # dots are dialogue, not a rule
    "Yes\n--\nNo",                                                                        # too short to be a rule
    "He said - and I quote - nothing at all",                                            # dash inside normal text
    "I am going now\nYou stay here\nOkay then",                                           # plain multi-line dialogue
    "سلام حالت چطوره\nمن خوبم ممنون\nتو چطوری",
    "NOTE\n----------\nPress X to jump",                                                 # stop-list
    "Hello\n- - Hello there friend\nok",                                                  # dash-led dialogue line
])
def test_normal_text_is_never_turned_into_a_speaker(text):
    assert full(text)[0] is None
    assert split_speaker_rule(text) is None or "NOTE" not in text


def test_rule_in_the_middle_of_text_does_not_create_a_speaker():
    sp, sent = full("Line one is here.\nSecond line follows.\n-----------\nthird line text")
    assert sp is None
    assert split_speaker_rule("a b\nc d e f g\n----------\nz") is None


def test_option_off_means_off():
    assert full(f"محمود\n{TAT}\nسلام", detect=False)[0] is None
    assert full("محمود\nـــــ.ـــ.ـــ\nسلام", detect=False)[0] is None


def test_known_names_still_repair_ocr_slips():
    sp, _ = full("Lucla\n___________\nHi there", known=["Lucia"])
    assert sp == "Lucia"


def test_colon_text_is_never_normalised_again(monkeypatch):
    import transia.core.service as svcmod
    seen = []
    orig = svcmod.normalize_separator_layout
    monkeypatch.setattr(svcmod, "normalize_separator_layout", lambda t: (seen.append(t), orig(t))[1])
    full("مسعود: چطوری")
    assert seen == ["مسعود: چطوری"] and orig("مسعود: چطوری") == "مسعود: چطوری"


# ---- the ignore-word filter must not erase the rule ---------------------------------------------------------------------
def test_ignore_filter_keeps_the_rule_under_a_name_but_not_other_noise():
    f = build_filter(["اسپم"])
    assert f("JASON\n----------------\nWhere are you going?") == "JASON\n----------------\nWhere are you going?"
    assert f("محمود\n__________\nسلام") == "محمود\n__________\nسلام"
    assert f("Hello there.\n-----\nok") == "Hello there.\nok"
    assert f("اسپم\n-----\nok") == "ok"
    raw = f("JASON\n----------------\nWhere are you going?")
    assert full(raw) == ("JASON", ["Where are you going?"])


def test_ocr_spacing_noise_inside_dialogue_is_handled():
    sp, sent = full("محمود\n  ـ ـ ـ ـ ـ ـ ـ ـ  \n  سلام    چطوری؟  ")
    assert sp == "محمود" and sent and "سلام" in sent[0]


# ---- normalisation to "Name: Dialogue" (the main parser then does the rest) ------------------------------------------------
@pytest.mark.parametrize("raw,expected", [
    (f"محمود\n\n{TAT}\n\nسلام...", "محمود: سلام..."),
    (f"John\n\n{TAT}\n\nHello...", "John: Hello..."),
    ("John\n-----------\nHello there.\nHow are you?\nFine.", "John: Hello there. How are you? Fine."),     # several dialogue lines, name once
    ("محمود\nـــ.ـــ|ـــ\nسلام", "محمود: سلام"),
    (f"محمود ــــــــ\nسلام", "محمود: سلام"),
    ("محمود،\n--------\nسلام", "محمود: سلام"),
])
def test_rule_layout_becomes_name_colon_dialogue(raw, expected):
    assert normalize_separator_layout(raw) == expected


@pytest.mark.parametrize("raw", ["مسعود: چطوری...", "محمود:\n--------\nسلام", "Where are you going?\n--------\nNo idea", "Hello\n...\nWorld",
                                 "just one line", "A\nB\nC", "", "NOTE\n--------\nPress X", "He said\n-----\n"])
def test_invalid_or_already_colon_text_is_returned_unchanged(raw):
    assert normalize_separator_layout(raw) == raw


def test_never_double_colon_and_idempotent():
    out = normalize_separator_layout("محمود\n--------\nسلام")
    assert "::" not in out and normalize_separator_layout(out) == out


def test_rule_form_and_colon_form_give_identical_results_including_colour():
    from transia.core.speaker import SpeakerColors
    from transia.overlay.manager import build_segments
    a_sp, a_sent = full("محمود: سلام...")
    b_sp, b_sent = full(f"محمود\n\n{TAT}\n\nسلام...")
    assert (a_sp, a_sent) == (b_sp, b_sent) == ("محمود", ["سلام..."])
    colors = SpeakerColors({"مسعود": "#ff0000"})
    seg_a = build_segments(a_sp, "سلام...", colors)
    seg_b = build_segments(b_sp, "سلام...", colors)
    assert seg_a == seg_b and seg_b[0][0] == "محمود: " and seg_b[0][1] is not None        # shown WITH the colon, name coloured
    assert build_segments("مسعود", "x", colors)[0] == ("مسعود: ", "#ff0000")                # same system as the old known-name colour
    assert not any("ـ" * 3 in t for t, _ in seg_b)                                           # the rule is not in the subtitle


def test_option_off_leaves_text_alone_even_in_service():
    assert full(f"محمود\n{TAT}\nسلام", detect=False)[0] is None
