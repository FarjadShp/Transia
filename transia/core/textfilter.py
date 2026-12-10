"""Ignore-list: UI labels (``SKIP``, ``AUTO``, ``MENU`` ...) that overlap the subtitle region must not reach translation.

Words/phrases of ANY language can be listed. Two options (per profile):
  * ``inline``  - remove the phrase wherever it occurs in a line (default) | only drop lines that consist of nothing else;
  * ``case_sensitive`` - ``SKIP`` (a button) no longer touches ``skip`` inside dialogue.
Because the filtered text is what the change detector compares, a label that flickers in and out no longer
causes a re-translation either.
"""
from __future__ import annotations

import re
from typing import Callable

from .normalize import has_letters
from .speaker import looks_like_name
from .speaker_rule import is_noisy_rule

# scripts written without spaces between words: no "whole word" boundary can be applied there
_NO_SPACES = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\u0e00-\u0eff\u1780-\u17ff]")
_PERSIAN_VARIANTS = {"ی": "[یيى]", "ي": "[یيى]", "ى": "[یيى]", "ک": "[کك]", "ك": "[کك]"}   # typed with an Arabic keyboard or not
_ORPHAN = re.compile(r"(?:(?<=\s)|^)[:;,|·•\-–—_]+(?=\s|$)")


def _char_pattern(c: str) -> str:
    return _PERSIAN_VARIANTS.get(c) or re.escape(c)


def _phrase_pattern(phrase: str) -> str:
    body = r"\s+".join("".join(_char_pattern(c) for c in word) for word in phrase.split(" "))
    first, last = phrase[0], phrase[-1]
    start = r"(?<!\w)" if first.isalnum() and not _NO_SPACES.match(first) else ""
    end = r"(?!\w)" if last.isalnum() and not _NO_SPACES.match(last) else ""
    return f"{start}{body}{end}"


def build_filter(words: list[str], inline: bool = True, case_sensitive: bool = False) -> Callable[[str], str]:
    phrases = sorted({re.sub(r"\s+", " ", w).strip() for w in words if w and w.strip()}, key=len, reverse=True)
    if not phrases:
        return lambda text: text
    flags = re.UNICODE | (0 if case_sensitive else re.IGNORECASE)
    body = "|".join(_phrase_pattern(p) for p in phrases)
    pattern = re.compile(f"(?:{body})", flags)
    whole_line = re.compile(rf"^[\W_]*(?:{body})[\W_]*$", flags)

    def apply(text: str) -> str:
        out = []
        for line in (text or "").split("\n"):
            if inline:
                # a removed phrase leaves a space - except in scripts that are written without spaces
                new, n = pattern.subn(lambda m: "" if _NO_SPACES.search(m.group(0)) else " ", line)
                if n:                                          # only lines that lost something get cleaned up
                    new = _ORPHAN.sub(" ", new)                # punctuation that belonged to the removed phrase (``log:``)
                    new = re.sub(r"\s{2,}", " ", new).strip(" \t-–—_|:·•")
                else:
                    new = line.strip()
            else:
                new = "" if whole_line.match(line.strip()) else line.strip()
            if new and has_letters(new, 1):
                out.append(new)
            elif new and out and is_noisy_rule(new) and looks_like_name(out[-1]):
                out.append(new)                                # keep the rule under a speaker name: speaker detection needs it
        return "\n".join(out)
    return apply
