"""Text normalization, hashing and sentence splitting.

The goal: trivial OCR/format differences (extra spaces, case, curly quotes,
line wraps) must never cause a repeated translation, while the stored text
keeps its original form for display.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
_ZERO_WIDTH_KEEP_ZWNJ = dict.fromkeys(map(ord, "\u200b\u200d\u2060\ufeff\u00ad"), None)
_PUNCT_MAP = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u02bc": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u00ab": '"', "\u00bb": '"',
    "\u2013": "-", "\u2014": "-", "\u2212": "-",
})
_WS = re.compile(r"\s+")


def clean_display(text: str, *, keep_zwnj: bool = False) -> str:
    """Light cleanup for showing/sending text (keeps case and punctuation).

    ``keep_zwnj=True`` is REQUIRED for Persian output: the half-space (U+200C)
    in words like «می‌روم» is meaningful and must survive.
    """
    text = unicodedata.normalize("NFKC", text or "")
    text = text.translate(_ZERO_WIDTH_KEEP_ZWNJ if keep_zwnj else _ZERO_WIDTH)
    text = text.replace("\u2026", "...")
    return _WS.sub(" ", text).strip()


def normalize_key(text: str) -> str:
    """Canonical form used ONLY for duplicate detection (never displayed)."""
    text = clean_display(text).translate(_PUNCT_MAP)
    return text.casefold()


def text_hash(text: str, src_lang: str, tgt_lang: str) -> str:
    key = f"{src_lang.lower()}\x1f{tgt_lang.lower()}\x1f{normalize_key(text)}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def normalize_persian(text: str) -> str:
    """Arabic yeh/kaf -> Persian, Arabic digits -> Persian digits."""
    table = {ord("ي"): "ی", ord("ك"): "ک", ord("ى"): "ی"}
    table.update({0x0660 + i: 0x06F0 + i for i in range(10)})
    return (text or "").translate(table)


# --- sentence splitting -------------------------------------------------------
_ABBREV = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "inc",
    "ltd", "no", "gen", "col", "sgt", "lt", "capt", "mt", "ave", "approx",
}
_SENT_END = re.compile(r"""([.!?]+["')\]]*)\s+(?=["'(\[]?\w)""")
_NEXT_OK = re.compile(r"""["'(\[]?[A-Z0-9]""")


def _join_wrapped_lines(text: str) -> str:
    """OCR returns wrapped subtitle lines separated by newlines: re-join them."""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)          # hyphenated wrap
    return re.sub(r"\s*\n\s*", " ", text)


def split_sentences(text: str) -> list[str]:
    text = clean_display(_join_wrapped_lines(text or ""))
    if not text:
        return []
    parts: list[str] = []
    start = 0
    for m in _SENT_END.finditer(text):
        chunk = text[start:m.end(1)]
        terminator = m.group(1)
        if "!" not in terminator and "?" not in terminator and not _NEXT_OK.match(text, m.end()):
            continue                         # "wait... and then" / "3. it": a lone '.' needs a capital next
        last_word = re.findall(r"([A-Za-z]+)\.$", chunk)
        if last_word and last_word[-1].lower() in _ABBREV:
            continue                                         # "Dr. Smith" is not a boundary
        parts.append(chunk.strip())
        start = m.end()
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def has_letters(text: str, minimum: int = 2) -> bool:
    return sum(ch.isalpha() for ch in text or "") >= minimum
