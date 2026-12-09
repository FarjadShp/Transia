"""Speaker-name detection (``JASON: Where are you going?``) and colouring.

Independent of any game: a name is 1-3 short words before a colon, followed
by dialogue text. A configurable stop-list avoids false positives such as
``NOTE:`` or ``OBJECTIVE:``. OCR slips (``Lucla`` for ``Lucia``) are repaired
by fuzzy matching against names the user/game already knows.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
import zlib
from dataclasses import dataclass

_SPEAKER_RE = re.compile(
    r"^\s*(?P<name>[^\W\d_][^\W\d_.'’\- ]{0,19}(?:[ .'’\-][^\W\d_][^\W\d_.'’\-]{0,19}){0,2})\s*[:：]\s*(?P<body>\S.*)$",
    re.S,
)
DEFAULT_STOPWORDS = frozenset({
    "note", "warning", "tip", "hint", "objective", "mission", "task", "goal",
    "press", "hold", "reward", "info", "error", "loading", "tutorial", "new",
    "quest", "chapter", "controls", "caution", "alert", "update", "status",
})
DEFAULT_PALETTE = ["#4fd1ff", "#ff6fae", "#ffd166", "#8be28b", "#c39bff", "#ff9f6e", "#7ee8d6", "#f4a3ff"]


@dataclass(frozen=True)
class SpeakerSplit:
    name: str | None
    body: str


def split_speaker(
    text: str,
    known_names: list[str] | None = None,
    stopwords: frozenset[str] = DEFAULT_STOPWORDS,
    fuzzy_cutoff: float = 0.8,
) -> SpeakerSplit:
    m = _SPEAKER_RE.match(text or "")
    if not m:
        return SpeakerSplit(None, text)
    name, body = m.group("name").strip(), m.group("body").strip()
    if name.casefold() in stopwords or any(w.casefold() in stopwords for w in name.split()):
        return SpeakerSplit(None, text)
    if known_names:
        fixed = _repair(name, known_names, fuzzy_cutoff)
        if fixed:
            name = fixed
    return SpeakerSplit(name, body)


def _repair(name: str, known: list[str], cutoff: float) -> str | None:
    by_fold = {k.casefold(): k for k in known}
    if name.casefold() in by_fold:
        return by_fold[name.casefold()]
    best = difflib.get_close_matches(name.casefold(), list(by_fold), n=1, cutoff=cutoff)
    return by_fold[best[0]] if best else None


class SpeakerColors:
    """User-defined colours with stable automatic assignment for new names."""

    def __init__(self, mapping: dict[str, str] | None = None, palette: list[str] | None = None,
                 enabled: bool = True):
        self.enabled = enabled
        self.palette = list(palette or DEFAULT_PALETTE)
        self.mapping = {k.casefold(): v for k, v in (mapping or {}).items()}

    def set(self, name: str, color: str) -> None:
        self.mapping[name.casefold()] = color

    def color_for(self, name: str | None) -> str | None:
        if not self.enabled or not name:
            return None
        key = name.casefold()
        if key in self.mapping:
            return self.mapping[key]
        return self.palette[zlib.crc32(key.encode("utf-8")) % len(self.palette)]


# ---- name on its own line, optionally followed by a separator line --------------------------------------------
_SEP_EXTRA = set("-_=~\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u0640\u00af\u203e")        # hyphens, dashes, minus, tatweel, macron
_NAME_CHARS = re.compile(r"^[^\W\d_][\w .'\u2019\-]{0,29}$", re.UNICODE)
_TERMINAL = tuple(".!?\u2026,;:\u061f\u060c\u061b")


def is_separator_line(line: str) -> bool:
    """A horizontal rule as OCR renders it: ``-----``, ``_____``, ``====``, ``———``, ``ـــــ``, box-drawing lines..."""
    t = "".join(line.split())
    if len(t) < 3:
        return False
    for ch in t:
        if ch in _SEP_EXTRA or "\u2500" <= ch <= "\u257f" or unicodedata.category(ch) in ("Pd", "Pc"):
            continue
        return False
    return True


def looks_like_name(text: str, stopwords: frozenset[str] = DEFAULT_STOPWORDS) -> bool:
    t = text.strip()
    if not t or len(t) > 30 or t.endswith(_TERMINAL):
        return False
    words = t.split()
    if len(words) > 4 or not _NAME_CHARS.match(t) or not any(c.isalpha() for c in t):
        return False
    return not any(w.casefold().strip(".'") in stopwords for w in words)


_SEPRUN = r"[-_=~\u2010-\u2015\u2212\u0640\u00af\u203e\u2500-\u257f]{3,}"
_INLINE_TAIL = re.compile(rf"^(?P<n>.+?)\s*{_SEPRUN}\s*$")
_INLINE_MID = re.compile(rf"^(?P<n>[^\W\d_][\w .'\u2019\-]{{0,29}}?)\s+{_SEPRUN}\s+(?P<b>\S.*)$")


def split_speaker_multiline(raw: str, known_names: list[str] | None = None,
                            stopwords: frozenset[str] = DEFAULT_STOPWORDS) -> SpeakerSplit | None:
    """Layouts where the name is NOT followed by a colon on the same line::

        NAME            NAME            NAME ----- text        NAME:
        --------        text            text                   text
        text

    Returns None when the text does not look like any of them (the caller then uses the normal colon rule).
    The name-alone-on-a-line layout without a separator is only accepted for names we already know
    (names in the speaker list), because a short first line is otherwise too often ordinary dialogue.
    """
    lines = [l.strip() for l in (raw or "").split("\n") if l.strip()]
    if len(lines) < 1:
        return None

    def body_of(rest: list[str]) -> str | None:
        rest = [l for l in rest if not is_separator_line(l)]
        return "\n".join(rest) if rest else None

    def fix(name: str) -> str:
        return _repair(name, known_names, 0.8) or name if known_names else name

    first = lines[0]
    # NAME:  (colon, text on the following lines)
    if len(lines) >= 2 and first.endswith(":") and looks_like_name(first[:-1], stopwords):
        b = body_of(lines[1:])
        if b:
            return SpeakerSplit(fix(first[:-1].strip()), b)
    # NAME / ------ / text
    if len(lines) >= 3 and looks_like_name(first, stopwords) and is_separator_line(lines[1]):
        b = body_of(lines[2:])
        if b:
            return SpeakerSplit(fix(first), b)
    # NAME ------ (rule on the same line) / text
    m = _INLINE_TAIL.match(first)
    if m and len(lines) >= 2 and looks_like_name(m.group("n"), stopwords):
        b = body_of(lines[1:])
        if b:
            return SpeakerSplit(fix(m.group("n").strip()), b)
    # NAME ------ text (all on one line)
    m = _INLINE_MID.match(first)
    if m and looks_like_name(m.group("n"), stopwords):
        b = body_of([m.group("b")] + lines[1:])
        if b:
            return SpeakerSplit(fix(m.group("n").strip()), b)
    # known name alone on the first line
    if len(lines) >= 2 and known_names and looks_like_name(first, stopwords) and not is_separator_line(lines[1]):
        hit = _repair(first, known_names, 0.8)
        if hit:
            b = body_of(lines[1:])
            if b:
                return SpeakerSplit(hit, b)
    return None
