"""UI localisation.

How it works
* The text written in the code is the SOURCE text (Persian). ``tr(text)`` returns its translation for the active UI language
  (or the source itself when there is none), so a missing translation never breaks the UI.
* Languages are plain JSON files in ``transia/locales/<code>.json`` (and, optionally, in ``<data dir>/locales`` for user files):
      {"meta": {"code": "en", "name": "English", "native": "English", "dir": "ltr"}, "strings": {"<source text>": "<translation>"}}
  Adding a language = dropping one file there. No code change. ``dir`` is ``rtl`` or ``ltr``.
* Switching language is instant: ``retranslate(root)`` walks the widgets and re-applies the text. No OCR / translation work is
  touched; nothing is re-created, so there is no restart and no measurable cost.
* The UI language is independent of the translation languages used by the translation engines (``general.src_lang/tgt_lang``).
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal

log = logging.getLogger("transia.i18n")
BUILTIN = Path(__file__).resolve().parent.parent / "locales"
DEFAULT_LANG = "en"
SOURCE_LANG = "fa"                                  # language the source strings are written in


class Language:
    def __init__(self, code: str, name: str, native: str, direction: str, strings: dict[str, str]):
        self.code, self.name, self.native, self.direction, self.strings = code, name, native, direction, strings

    @property
    def rtl(self) -> bool:
        return self.direction == "rtl"


class I18n(QObject):
    changed = Signal(str)                           # new language code

    def __init__(self, extra_dirs: list[Path] | None = None):
        super().__init__()
        self.dirs = [BUILTIN] + [Path(d) for d in (extra_dirs or [])]
        self.languages: dict[str, Language] = {}
        self.current: Language | None = None
        self._rev: dict[str, str] = {}              # translation -> source text (all languages), to re-translate existing widgets
        self.missing: set[str] = set()
        self.reload()
        self.set_language(DEFAULT_LANG, emit=False)

    # ---- loading -----------------------------------------------------------------------------------
    def reload(self) -> None:
        self.languages.clear()
        for d in self.dirs:
            for f in sorted(d.glob("*.json")) if d.is_dir() else []:
                try:
                    raw = json.loads(f.read_text(encoding="utf-8"))
                    meta = raw["meta"]
                    code = str(meta["code"])
                    strings = {str(k): str(v) for k, v in (raw.get("strings") or {}).items()}
                    self.languages[code] = Language(code, meta.get("name", code), meta.get("native", code),
                                                    "rtl" if meta.get("dir") == "rtl" else "ltr", strings)
                except (OSError, ValueError, KeyError, TypeError) as exc:       # a broken file must not break the app
                    log.warning("ignoring locale file %s: %s", f, exc)
        if SOURCE_LANG not in self.languages:
            self.languages[SOURCE_LANG] = Language(SOURCE_LANG, "Persian", "فارسی", "rtl", {})
        self._rev = {}
        self._rrx = None
        for lang in self.languages.values():
            for src, t in lang.strings.items():
                self._rev.setdefault(t, src)

    def available(self) -> list[tuple[str, str]]:
        """[(code, native name)] - the English entry first, then the rest alphabetically."""
        items = sorted(self.languages.values(), key=lambda l: (l.code != DEFAULT_LANG, l.native.lower()))
        return [(l.code, l.native) for l in items]

    # ---- use ---------------------------------------------------------------------------------------
    @property
    def code(self) -> str:
        return self.current.code if self.current else DEFAULT_LANG

    @property
    def rtl(self) -> bool:
        return bool(self.current and self.current.rtl)

    def layout_direction(self):
        return Qt.LayoutDirection.RightToLeft if self.rtl else Qt.LayoutDirection.LeftToRight

    def set_language(self, code: str, emit: bool = True) -> str:
        lang = self.languages.get(code) or self.languages.get(DEFAULT_LANG) or self.languages[SOURCE_LANG]
        changed = self.current is not lang
        self.current = lang
        if emit and changed:
            self.changed.emit(lang.code)
        return lang.code

    def tr(self, text: str) -> str:
        if not text or self.current is None or self.current.code == SOURCE_LANG:
            return text
        out = self.current.strings.get(text)
        if out is None:
            out = self._segments(text)             # composed text: "• <b>name</b> — description", "For: <profile>", ...
            if out == text:
                self.missing.add(text)
            return out
        return out

    # ---- composed text -----------------------------------------------------------------------------
    _FA = re.compile("[\u0600-\u06FF]")

    def _segment_regex(self, lang: Language):
        rx = getattr(lang, "_rx", None)
        if rx is None:
            table = {k.strip(): v.strip() for k, v in lang.strings.items() if len(k.strip()) >= 4 and self._FA.search(k) and "{" not in k}
            keys = sorted(table, key=len, reverse=True)
            edge = "[\\u0600-\\u06FF\\u200c]"
            rx = (re.compile(f"(?<!{edge})(?:" + "|".join(re.escape(k) for k in keys) + f")(?!{edge})"), table) if keys else False
            lang._rx = rx
        return rx

    def _segments(self, text: str) -> str:
        """Translate the known phrases inside a longer text (e.g. a bullet or a label that embeds a profile name)."""
        if not self._FA.search(text) or self.current is None:
            return text
        rx = self._segment_regex(self.current)
        return rx[0].sub(lambda m: rx[1][m.group(0)], text) if rx else text

    def _reverse_segments(self, text: str) -> str:
        """Back to the source language for composed text (only long, unambiguous translations are replaced)."""
        rx = getattr(self, "_rrx", None)
        if rx is None:
            keys = sorted((v for v in self._rev if len(v) >= 12 and not self._FA.search(v) and "{" not in v), key=len, reverse=True)
            rx = self._rrx = re.compile("|".join(re.escape(k) for k in keys)) if keys else False
        return rx.sub(lambda m: self._rev[m.group(0)], text) if rx else text

    def source_of(self, text: str) -> str:
        """Source text behind a string that may already be translated (identity for unknown / dynamic text)."""
        got = self._rev.get(text)
        if got is not None:
            return got
        return self._reverse_segments(text) if text and not self._FA.search(text) else text

    def retr(self, text: str) -> str:
        """Re-translate text that may already be in another language."""
        return self.tr(self.source_of(text))


i18n = I18n()


def tr(text: str) -> str:
    return i18n.tr(text)


def trf(text: str, **kw) -> str:
    """Translate a template and fill ``{name}`` placeholders (keeps f-string-like messages translatable)."""
    return i18n.tr(text).format(**kw)


# ---- re-translating live widgets -----------------------------------------------------------------
def retranslate(root) -> None:
    """Apply the active language to every text-bearing widget under ``root`` (and root itself)."""
    from PySide6.QtWidgets import (QAbstractButton, QComboBox, QGroupBox, QLabel, QLineEdit, QListWidget, QPlainTextEdit,
                                   QSpinBox, QTableWidget, QWidget)
    r = i18n.retr
    widgets = [root] + root.findChildren(QWidget) if isinstance(root, QWidget) else []
    for w in widgets:
        tip = w.toolTip()
        if tip:
            nt = r(tip)
            if nt != tip:
                w.setToolTip(nt)
        if isinstance(w, QLabel):
            t = w.text()
            if t:
                nt = r(t)
                if nt != t:
                    w.setText(nt)
        elif isinstance(w, QAbstractButton):
            t = w.text()
            if t:
                nt = r(t)
                if nt != t:
                    w.setText(nt)
        elif isinstance(w, QGroupBox):
            w.setTitle(r(w.title()))
        elif isinstance(w, QComboBox):
            for i in range(w.count()):
                t = w.itemText(i)
                nt = r(t)
                if nt != t:
                    w.setItemText(i, nt)
            if w.isEditable() and w.lineEdit() is not None:
                w.lineEdit().setPlaceholderText(r(w.lineEdit().placeholderText()))
        elif isinstance(w, (QLineEdit, QPlainTextEdit)):
            w.setPlaceholderText(r(w.placeholderText()))
        elif isinstance(w, QSpinBox):
            suf = w.suffix()
            if suf.strip():
                lead = suf[:len(suf) - len(suf.lstrip())]
                w.setSuffix(lead + r(suf.strip()))
        elif isinstance(w, QListWidget):
            for i in range(w.count()):
                it = w.item(i)
                it.setText(r(it.text()))
        elif isinstance(w, QTableWidget):
            for i in range(w.columnCount()):
                it = w.horizontalHeaderItem(i)
                if it is not None:
                    it.setText(r(it.text()))


# ---- automatic translation of text set from code ---------------------------------------------------
_SHIMMED = False


def install_shims() -> None:
    """Route text set through the common Qt setters (labels, buttons, tooltips, status bar, tray, placeholders) via ``tr``.

    Constant messages written anywhere in the code (status lines, results, errors) therefore follow the UI language without
    every call site being edited; text with embedded values (f-strings) is translated where it is built (``trf``).
    """
    global _SHIMMED
    if _SHIMMED:
        return
    from PySide6.QtWidgets import (QAbstractButton, QGroupBox, QLabel, QLineEdit, QPlainTextEdit, QStatusBar, QSystemTrayIcon, QWidget)

    def wrap(cls, name, idx=0):
        orig = getattr(cls, name)

        def inner(self, *a, **k):
            if len(a) > idx and isinstance(a[idx], str):
                a = a[:idx] + (i18n.tr(a[idx]),) + a[idx + 1:]
            return orig(self, *a, **k)
        inner.__name__ = name
        try:
            setattr(cls, name, inner)
        except (TypeError, AttributeError):                       # pragma: no cover - a binding that forbids patching
            log.warning("could not patch %s.%s", cls.__name__, name)

    for cls, name, idx in ((QLabel, "setText", 0), (QAbstractButton, "setText", 0), (QGroupBox, "setTitle", 0), (QWidget, "setToolTip", 0),
                           (QLineEdit, "setPlaceholderText", 0), (QPlainTextEdit, "setPlaceholderText", 0),
                           (QStatusBar, "showMessage", 0), (QSystemTrayIcon, "showMessage", 0), (QSystemTrayIcon, "showMessage", 1)):
        wrap(cls, name, idx)
    _SHIMMED = True
