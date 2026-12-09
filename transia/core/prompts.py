"""Editable translation prompts (per engine / per game) + fixed protocol suffix.

Users edit only the *style* part. The id/JSON protocol is appended by code so
that no custom prompt can break sentence-to-translation matching.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path

DEFAULT_STYLE_PROMPT = """You are a professional video-game localization translator.
Translate from {source_language} to {target_language}.
- Natural, fluent, spoken-style {target_language}; never a word-by-word calque.
- Preserve each character's tone, slang, sarcasm and emotion.
- Translate gaming terms with the wording players actually use.
- Do NOT change character or place names unless the glossary says so.
- Keep dialogue structure; do not merge or split sentences.
- Do not add explanations, notes or commentary. Output only translations.
{game_line}{glossary_block}{context_block}"""

PROTOCOL_SUFFIX = """
Input is a JSON array of objects {"id": number, "text": string}.
Reply with ONLY a JSON object: {"translations": [{"id": number, "text": string}]}
Return exactly one entry per input id, using the same ids. No markdown."""


@dataclass
class Prompt:
    id: str
    name: str
    text: str
    builtin: bool = False


DEFAULT_PROMPT = Prompt("default", "پیش‌فرض (بازی)", DEFAULT_STYLE_PROMPT, builtin=True)


def render_system_prompt(style: str, *, source_language: str, target_language: str,
                         game: str = "", glossary: dict[str, str] | None = None,
                         context: list[str] | None = None) -> str:
    glossary_block = ""
    if glossary:
        lines = "\n".join(f"  {k} -> {v}" for k, v in glossary.items())
        glossary_block = f"\nMandatory glossary (if both sides are equal, keep as is):\n{lines}\n"
    context_block = ""
    if context:
        context_block = "\nPrevious lines (context only, do NOT translate them):\n" + "\n".join(
            f"  {c}" for c in context[-10:]) + "\n"
    values = {"source_language": source_language, "target_language": target_language,
              "game_line": f"- The game is: {game}.\n" if game else "",
              "glossary_block": glossary_block, "context_block": context_block}
    # Only the known placeholders are replaced. Anything else — stray braces,
    # JSON examples in a user's prompt — is kept literally and can never crash.
    text = _PLACEHOLDER.sub(lambda m: values[m.group(1)], style)
    return text.rstrip() + "\n" + PROTOCOL_SUFFIX


_PLACEHOLDER = re.compile(r"\{(source_language|target_language|game_line|glossary_block|context_block)\}")


class PromptStore:
    """JSON-persisted prompts with assignment per engine and per game."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.prompts: dict[str, Prompt] = {DEFAULT_PROMPT.id: DEFAULT_PROMPT}
        self.by_engine: dict[str, str] = {}
        self.by_game: dict[str, str] = {}
        self.active_id = DEFAULT_PROMPT.id
        if self.path and self.path.is_file():
            self._load()

    def add(self, name: str, text: str) -> Prompt:
        p = Prompt(uuid.uuid4().hex[:8], name.strip() or "بدون نام", text)
        self.prompts[p.id] = p
        self.save()
        return p

    def update(self, prompt_id: str, *, name: str | None = None, text: str | None = None) -> None:
        p = self.prompts[prompt_id]
        if p.builtin:
            raise ValueError("پرامپت پیش‌فرض قابل ویرایش نیست؛ از آن نسخه‌ی جدید بسازید.")
        if name is not None:
            p.name = name
        if text is not None:
            p.text = text
        self.save()

    def delete(self, prompt_id: str) -> None:
        if self.prompts[prompt_id].builtin:
            raise ValueError("پرامپت پیش‌فرض قابل حذف نیست.")
        del self.prompts[prompt_id]
        for m in (self.by_engine, self.by_game):
            for k in [k for k, v in m.items() if v == prompt_id]:
                del m[k]
        if self.active_id == prompt_id:
            self.active_id = DEFAULT_PROMPT.id
        self.save()

    def resolve(self, engine_id: str = "", game: str = "") -> Prompt:
        """Priority: game-specific > engine-specific > active > default."""
        for table, key in ((self.by_game, game), (self.by_engine, engine_id)):
            pid = table.get(key)
            if pid in self.prompts:
                return self.prompts[pid]
        return self.prompts.get(self.active_id, DEFAULT_PROMPT)

    def save(self) -> None:
        if not self.path:
            return
        data = {"active": self.active_id, "by_engine": self.by_engine, "by_game": self.by_game,
                "prompts": [asdict(p) for p in self.prompts.values() if not p.builtin]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for d in data.get("prompts", []):
                self.prompts[d["id"]] = Prompt(d["id"], d["name"], d["text"])
            self.by_engine = dict(data.get("by_engine", {}))
            self.by_game = dict(data.get("by_game", {}))
            self.active_id = data.get("active", DEFAULT_PROMPT.id)
        except (OSError, ValueError, KeyError, TypeError):
            bad = self.path.with_suffix(".corrupt")
            self.path.replace(bad)       # keep the broken file, start clean
