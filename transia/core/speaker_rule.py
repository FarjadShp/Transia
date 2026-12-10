"""Complementary speaker detection for the "name / horizontal rule / dialogue" layout, tolerant of OCR noise.

    محمود
    ــــــــــــــــــــــــــــــــ
    سلام...

This module is ONLY a second chance: ``translate_block`` tries the existing detectors first (strict separator layouts and
the ``NAME:`` rule, both untouched) and calls this one when they found no name. Real OCR often reads a long rule as
a mix of look-alike characters (``ـــ.ــ|ـــ``, ``_ _ . _``, ``ـــا ـــ``) or leaves punctuation on the name (``محمود ،``);
the strict detectors reject those, this one accepts them - but only for a rule that stands on its own line.
"""
from __future__ import annotations

import unicodedata

from .speaker import DEFAULT_STOPWORDS, SpeakerSplit, _repair, is_separator_line, looks_like_name

_RULE = set("-_=~\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u0640\u00af\u203e\u2e3a\u2e3b")
_NOISE = set(".\u00b7\u2022\u2219\u2027|/\\*#+:;,'`\u00b4\u02c9\u00a6\u2017\u066d\u06d4")      # what OCR sprinkles into a long rule
_NAME_TRIM = " \t|\u2022\u00b7*_\u0640-\u2013\u2014.:\u060c,;!\u061b"                          # junk OCR leaves around a name
MIN_RULE_LEN = 6                                                                                    # a rule is long; "..." or "--" is dialogue


def _is_rule_char(ch: str) -> bool:
    return ch in _RULE or "\u2500" <= ch <= "\u257f" or unicodedata.category(ch) in ("Pd", "Pc")


def is_noisy_rule(line: str) -> bool:
    """A line that is (almost) only rule characters: >=60% rule chars, rule+noise >=80%, at most ~20% anything else."""
    if is_separator_line(line):
        return True
    t = "".join((line or "").split())
    n = len(t)
    if n < MIN_RULE_LEN:
        return False
    rule = sum(_is_rule_char(c) for c in t)
    noise = sum(c in _NOISE for c in t)
    other = n - rule - noise
    return rule >= 4 and rule / n >= 0.6 and (rule + noise) / n >= 0.8 and other <= max(1, int(n * 0.2))


def _clean_name(line: str) -> str:
    return " ".join(line.strip(_NAME_TRIM).split())


def _body(lines: list[str]) -> str | None:
    rest = [l for l in lines if not is_noisy_rule(l)]
    return "\n".join(rest) if rest else None


def split_speaker_rule(raw: str, known_names: list[str] | None = None,
                       stopwords: frozenset[str] = DEFAULT_STOPWORDS) -> SpeakerSplit | None:
    """name line + rule line (+ dialogue), or ``name ----- `` on one line followed by dialogue. None when the layout is absent."""
    lines = [l.strip() for l in (raw or "").split("\n") if l.strip()]
    if len(lines) < 2:
        return None

    def fix(name: str) -> str:
        return (_repair(name, known_names, 0.8) or name) if known_names else name

    first = lines[0]
    # NAME / rule / dialogue
    if is_noisy_rule(lines[1]) and not is_noisy_rule(first):
        name = _clean_name(first)
        if name and looks_like_name(name, stopwords):
            b = _body(lines[2:])
            if b:
                return SpeakerSplit(fix(name), b)
    # NAME rule (same line) / dialogue: peel the rule off the end of the first line
    parts = first.split()
    for cut in range(len(parts) - 1, 0, -1):
        head, tail = " ".join(parts[:cut]), " ".join(parts[cut:])
        if is_noisy_rule(tail):
            name = _clean_name(head)
            if name and looks_like_name(name, stopwords) and not is_noisy_rule(head):
                b = _body(lines[1:])
                if b:
                    return SpeakerSplit(fix(name), b)
            break
    return None


def normalize_separator_layout(raw: str, stopwords: frozenset[str] = DEFAULT_STOPWORDS) -> str:
    """``NAME / rule / dialogue`` -> ``NAME: dialogue`` (the form the main parser already understands).

    Runs BEFORE the existing parser, only when the user enabled "name detection with a separator line". The result then goes
    through exactly the same ``NAME:`` path (same name/dialogue split, same colour). Returns the text UNCHANGED when:
    the layout is absent/invalid, or the name already carries a colon (never produces ``::``).
    """
    lines = [l.strip() for l in (raw or "").split("\n") if l.strip()]
    if len(lines) < 2 or lines[0].rstrip().endswith((":", "\uff1a")):
        return raw
    found = split_speaker_rule(raw, None, stopwords)
    if found is None or not found.name or ":" in found.name:
        return raw
    return f"{found.name}: {' '.join(found.body.split())}"
