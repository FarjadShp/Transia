"""Game profiles.

A profile is a game's own bundle: translation bank, translation regions, game window,
prompt assignment and ignore-words. The empty name ("") is the built-in default profile.
The active profile is ``settings['general.game']`` (kept as is, so every existing place keeps working).
"""
from __future__ import annotations

import re
from typing import Callable

DEFAULT_LABEL = "عمومی (بدون پروفایل)"
MAX_NAME = 60
MAX_PHRASE = 200
_BAD = re.compile(r"[\x00-\x1f\\/:*?\"<>|]")


class ProfileError(ValueError):
    pass


def slug(name: str) -> str:
    from .tm import BankManager
    return BankManager.slug(name)


class ProfileManager:
    def __init__(self, settings, banks, prompts, regions):
        self.settings, self.banks, self.prompts, self.regions = settings, banks, prompts, regions

    # ---- listing ------------------------------------------------------------------------------
    def names(self) -> list[str]:
        return sorted(self.settings.get("profiles", []) or [], key=str.casefold)

    def active(self) -> str:
        return self.settings.get("general.game", "") or ""

    def label(self, name: str) -> str:
        return name or DEFAULT_LABEL

    def exists(self, name: str) -> bool:
        return any(slug(n) == slug(name) for n in self.names())

    def migrate(self) -> None:
        """Make sure every game that already has data shows up as a profile (older versions only had a 'game' text)."""
        known = {slug(n): n for n in self.names()}
        found = [self.active()] + list((self.prompts.by_game or {}).keys()) + [r.profile for r in self.regions.all_profiles()]
        found += [self.banks.display_name(b) for b in self.banks.list_banks() if b != "_global"]
        changed = False
        for n in found:
            if n and slug(n) not in known:
                known[slug(n)] = n
                changed = True
        if changed:
            self.settings.set("profiles", sorted(known.values(), key=str.casefold))

    # ---- create / activate / delete --------------------------------------------------------------------
    @staticmethod
    def clean(name: str) -> str:
        n = _BAD.sub(" ", (name or "")).strip()
        return re.sub(r"\s+", " ", n)

    def create(self, name: str) -> str:
        n = self.clean(name)
        if not n:
            raise ProfileError("نام پروفایل نمی‌تواند خالی باشد.")
        if len(n) > MAX_NAME:
            raise ProfileError(f"نام پروفایل حداکثر {MAX_NAME} نویسه است.")
        if self.exists(n):
            raise ProfileError("پروفایلی با این نام (یا نامِ مشابه) از قبل وجود دارد.")
        self.settings.set("profiles", sorted(self.names() + [n], key=str.casefold))
        self.banks.open(n)                                    # create its (empty) bank now so it appears everywhere
        return n

    def set_active(self, name: str) -> None:
        name = name or ""
        if name and not self.exists(name):
            raise ProfileError("چنین پروفایلی وجود ندارد.")
        canonical = next((n for n in self.names() if slug(n) == slug(name)), "") if name else ""
        if canonical != self.active():
            self.settings.set("general.game", canonical)

    def delete(self, name: str, delete_bank: bool = False) -> dict:
        """Remove the profile and everything that belongs to it. Returns what was removed (for the UI message)."""
        if not name:
            raise ProfileError("پروفایل پیش‌فرض قابل حذف نیست.")
        if not self.exists(name):
            raise ProfileError("چنین پروفایلی وجود ندارد.")
        canonical = next(n for n in self.names() if slug(n) == slug(name))
        was_active = self.active() == canonical
        if was_active:
            self.settings.set("general.game", "", save=False)       # leave the profile first (switches bank/regions)
        removed_regions = self.regions.remove_profile(canonical)
        self.prompts.by_game.pop(canonical, None)
        self.prompts.save()
        data = dict(self.settings.get("profile_data", {}) or {})
        data.pop(canonical, None)
        self.settings.set("profile_data", data, save=False)
        self.settings.set("profiles", [n for n in self.names() if n != canonical])
        bank_deleted = self.banks.delete(canonical) if delete_bank else False
        return {"regions": removed_regions, "bank_deleted": bank_deleted, "was_active": was_active}

    # ---- per-profile data -----------------------------------------------------------------------------------
    def data(self, name: str | None = None) -> dict:
        name = self.active() if name is None else name
        return dict((self.settings.get("profile_data", {}) or {}).get(name, {}))

    def set_data(self, key: str, value, name: str | None = None) -> None:
        name = self.active() if name is None else name
        all_data = dict(self.settings.get("profile_data", {}) or {})
        entry = dict(all_data.get(name, {}))
        entry[key] = value
        all_data[name] = entry
        self.settings.set("profile_data", all_data)

    def ignore_words(self, name: str | None = None) -> list[str]:
        return [w for w in self.data(name).get("ignore_words", []) if isinstance(w, str) and w.strip()]

    def add_ignore_words(self, raw: str, name: str | None = None) -> list[str]:
        """Accepts several words/phrases separated by commas, ';' or new lines. Returns the ones that were new."""
        current = self.ignore_words(name)
        have = {w.casefold() for w in current}
        added = []
        for part in re.split(r"[,\n;،؛]+", raw or ""):
            w = re.sub(r"\s+", " ", part).strip()
            if w and w.casefold() not in have and len(w) <= MAX_PHRASE:
                current.append(w)
                have.add(w.casefold())
                added.append(w)
        if added:
            self.set_data("ignore_words", current, name)
        return added

    def add_ignore_phrases(self, phrases: list[str], name: str | None = None) -> tuple[list[str], list[str]]:
        """Add whole phrases as they are (no splitting on commas). Returns (added or already present, rejected)."""
        current = self.ignore_words(name)
        have = {w.casefold() for w in current}
        ok, rejected, new = [], [], False
        for raw in phrases:
            w = re.sub(r"\s+", " ", raw or "").strip()
            if not w or len(w) > MAX_PHRASE:
                rejected.append(raw)
                continue
            if w.casefold() not in have:
                current.append(w)
                have.add(w.casefold())
                new = True
            ok.append(w)
        if new:
            self.set_data("ignore_words", current, name)
        return ok, rejected

    def ignore_options(self, name: str | None = None) -> tuple[bool, bool]:
        """(inline, case_sensitive)"""
        d = self.data(name)
        return bool(d.get("ignore_inline", True)), bool(d.get("ignore_case", False))

    def set_ignore_option(self, key: str, value: bool, name: str | None = None) -> None:
        self.set_data({"inline": "ignore_inline", "case": "ignore_case"}[key], bool(value), name)

    def remove_ignore_words(self, words: list[str], name: str | None = None) -> None:
        drop = {w.casefold() for w in words}
        self.set_data("ignore_words", [w for w in self.ignore_words(name) if w.casefold() not in drop], name)
