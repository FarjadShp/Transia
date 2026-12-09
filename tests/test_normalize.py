from transia.core.normalize import clean_display, normalize_key, split_sentences, text_hash, has_letters
from transia.core.speaker import SpeakerColors, split_speaker


def test_hash_ignores_space_case_quotes():
    a = text_hash("Where  are you   going?", "en", "fa")
    b = text_hash("where are you going?", "en", "fa")
    c = text_hash("Don’t go", "en", "fa")
    d = text_hash("Don't go", "en", "fa")
    assert a == b and c == d


def test_hash_differs_by_language_and_text():
    assert text_hash("Hi", "en", "fa") != text_hash("Hi", "en", "ar")
    assert text_hash("Hi", "en", "fa") != text_hash("Hello", "en", "fa")


def test_zero_width_and_ellipsis():
    assert clean_display("He\u200bllo\u2026") == "Hello..."
    assert normalize_key("A\u00a0 B") == "a b"


def test_split_sentences_basic_and_wrapped():
    assert split_sentences("Get in. We're leaving now! Why?") == ["Get in.", "We're leaving now!", "Why?"]
    assert split_sentences("I told you to wait\nfor me.") == ["I told you to wait for me."]
    assert split_sentences("con-\ntinue now.") == ["continue now."]


def test_split_sentences_abbreviations_and_decimals():
    assert split_sentences("Dr. Smith is here. Come on.") == ["Dr. Smith is here.", "Come on."]
    assert split_sentences("It costs 3.50 dollars.") == ["It costs 3.50 dollars."]
    assert split_sentences("") == [] and split_sentences("   \n ") == []


def test_has_letters():
    assert has_letters("Hi") and not has_letters("...!!") and not has_letters("12:30")


def test_speaker_split_and_false_positives():
    s = split_speaker("JASON: Where are you going?")
    assert (s.name, s.body) == ("JASON", "Where are you going?")
    assert split_speaker("NOTE: Press X to jump").name is None
    assert split_speaker("Meet me at 10:30 sharp").name is None
    assert split_speaker("Lucia Caminos: Hey.").name == "Lucia Caminos"
    assert split_speaker("This is a sentence: with a colon later on and many words").name is None


def test_speaker_fuzzy_repair_of_ocr_slip():
    assert split_speaker("Lucla: Hey", known_names=["Lucia", "Jason"]).name == "Lucia"
    assert split_speaker("Zed: Hey", known_names=["Lucia", "Jason"]).name == "Zed"


def test_speaker_colors():
    c = SpeakerColors({"Jason": "#00ff00"})
    assert c.color_for("JASON") == "#00ff00"
    assert c.color_for("Nobody") == c.color_for("nobody") is not None
    assert SpeakerColors(enabled=False).color_for("Jason") is None


def test_split_regressions_lowercase_after_question_but_not_after_ellipsis():
    assert split_sentences("what? no way. Really!") == ["what?", "no way.", "Really!"]
    assert split_sentences("Wait... and then it ended.") == ["Wait... and then it ended."]
    assert split_sentences("Hey! come here") == ["Hey!", "come here"]
