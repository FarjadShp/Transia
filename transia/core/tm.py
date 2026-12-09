"""Translation Memory: sentence-level store on SQLite with import/export.

* One row per (normalized text, src, tgt) hash -> no duplicates, ever.
* Manual edits are protected: engine output never overwrites ``manual=1``.
* Import re-computes every hash from the source text (a shared file is never
  trusted), validates rows, and merges without creating duplicates.
* Thread-safe (single connection + lock, WAL mode).
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, asdict
from pathlib import Path

from .normalize import clean_display, text_hash

SCHEMA_VERSION = 1
FORMAT_NAME = "transia-tm"


@dataclass
class TMEntry:
    hash: str
    source: str
    translation: str
    src_lang: str
    tgt_lang: str
    engine: str = ""
    model: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    manual: bool = False
    hits: int = 0


@dataclass
class ImportStats:
    added: int = 0
    updated: int = 0
    skipped: int = 0
    invalid: int = 0

    def __str__(self) -> str:
        return f"added={self.added} updated={self.updated} skipped={self.skipped} invalid={self.invalid}"


class TMError(Exception):
    pass


_DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS entries (
    hash        TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    translation TEXT NOT NULL,
    src_lang    TEXT NOT NULL,
    tgt_lang    TEXT NOT NULL,
    engine      TEXT NOT NULL DEFAULT '',
    model       TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL,
    manual      INTEGER NOT NULL DEFAULT 0,
    hits        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_entries_lang ON entries (src_lang, tgt_lang);
"""
_COLS = "hash,source,translation,src_lang,tgt_lang,engine,model,created_at,updated_at,manual,hits"


def _row(r) -> TMEntry:
    return TMEntry(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], bool(r[9]), r[10])


def _like_escape(s: str) -> str:
    return re.sub(r"([\\%_])", r"\\\1", s)


class TranslationMemory:
    def __init__(self, path: str | Path = ":memory:", name: str = ""):
        self.path = str(path)
        self._lock = threading.RLock()
        self._hits: dict[str, int] = {}                  # hit counters are batched: no disk commit per lookup
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        with self._lock:
            if self.path != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(_DDL)
            self._db.execute("INSERT OR IGNORE INTO meta VALUES ('schema', ?)", (str(SCHEMA_VERSION),))
            if name:
                self._db.execute("INSERT OR REPLACE INTO meta VALUES ('name', ?)", (name,))
            self._db.commit()

    # ---- lifecycle -----------------------------------------------------------
    def close(self) -> None:
        with self._lock:
            self._flush_hits()
            self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- read ----------------------------------------------------------------
    def get(self, source: str, src_lang: str, tgt_lang: str, *, count_hit: bool = True) -> TMEntry | None:
        h = text_hash(source, src_lang, tgt_lang)
        with self._lock:
            r = self._db.execute(f"SELECT {_COLS} FROM entries WHERE hash=?", (h,)).fetchone()
            if r and count_hit:
                self._hits[h] = self._hits.get(h, 0) + 1
                if sum(self._hits.values()) >= 50:
                    self._flush_hits()
        if not r:
            return None
        e = _row(r)
        e.hits += self._hits.get(h, 0)
        return e

    def _flush_hits(self) -> None:
        with self._lock:
            if not self._hits:
                return
            self._db.executemany("UPDATE entries SET hits=hits+? WHERE hash=?", [(n, h) for h, n in self._hits.items()])
            self._hits.clear()
            self._db.commit()

    def count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]

    def count_matching(self, query: str = "") -> int:
        if not query.strip():
            return self.count()
        q = f"%{_like_escape(query.strip())}%"
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM entries WHERE source LIKE ? ESCAPE '\\' OR translation LIKE ? ESCAPE '\\'",
                                    (q, q)).fetchone()[0]

    def search(self, query: str = "", limit: int = 100, offset: int = 0) -> list[TMEntry]:
        with self._lock:
            self._flush_hits()
            if query.strip():
                q = f"%{_like_escape(query.strip())}%"
                rows = self._db.execute(
                    f"SELECT {_COLS} FROM entries WHERE source LIKE ? ESCAPE '\\' OR translation LIKE ? ESCAPE '\\' "
                    "ORDER BY updated_at DESC LIMIT ? OFFSET ?", (q, q, limit, offset)).fetchall()
            else:
                rows = self._db.execute(
                    f"SELECT {_COLS} FROM entries ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                    (limit, offset)).fetchall()
        return [_row(r) for r in rows]

    # ---- write ---------------------------------------------------------------
    def put(self, source: str, translation: str, src_lang: str, tgt_lang: str, *,
            engine: str = "", model: str = "", manual: bool = False) -> bool:
        """Insert or refresh. Returns True if the store changed.

        Engine output never replaces a manual edit; an identical translation
        is not rewritten.
        """
        source, translation = clean_display(source), clean_display(translation, keep_zwnj=True)
        if not source or not translation:
            return False
        h, now = text_hash(source, src_lang, tgt_lang), time.time()
        with self._lock:
            cur = self._db.execute("SELECT translation, manual FROM entries WHERE hash=?", (h,)).fetchone()
            if cur is None:
                self._db.execute(
                    f"INSERT INTO entries ({_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,0)",
                    (h, source, translation, src_lang, tgt_lang, engine, model, now, now, int(manual)))
            else:
                old_tr, old_manual = cur
                if old_manual and not manual:
                    return False
                if old_tr == translation and bool(old_manual) == manual:
                    return False
                self._db.execute(
                    "UPDATE entries SET translation=?, engine=?, model=?, updated_at=?, manual=? WHERE hash=?",
                    (translation, engine, model, now, int(manual), h))
            self._db.commit()
        return True

    def update_translation(self, entry_hash: str, translation: str) -> bool:
        """User edit from the UI: marks the entry as manual (protected)."""
        translation = clean_display(translation, keep_zwnj=True)
        if not translation:
            return False
        with self._lock:
            n = self._db.execute(
                "UPDATE entries SET translation=?, manual=1, engine='manual', model='', updated_at=? WHERE hash=?",
                (translation, time.time(), entry_hash)).rowcount
            self._db.commit()
        return n > 0

    def update_source(self, entry_hash: str, new_source: str) -> str:
        """Fix the ORIGINAL text of an entry. Returns 'ok' | 'empty' | 'missing' | 'duplicate'.

        The lookup key is derived from the text, so the entry is re-keyed; if another entry already has the new text
        nothing is changed (two entries for one sentence would defeat the memory).
        """
        new_source = clean_display(new_source)
        if not new_source:
            return "empty"
        with self._lock:
            self._flush_hits()
            row = self._db.execute("SELECT src_lang, tgt_lang FROM entries WHERE hash=?", (entry_hash,)).fetchone()
            if row is None:
                return "missing"
            new_hash = text_hash(new_source, row[0], row[1])
            if new_hash != entry_hash and self._db.execute("SELECT 1 FROM entries WHERE hash=?", (new_hash,)).fetchone():
                return "duplicate"
            self._db.execute("UPDATE entries SET hash=?, source=?, updated_at=? WHERE hash=?",
                             (new_hash, new_source, time.time(), entry_hash))
            self._db.commit()
        return "ok"

    def delete(self, entry_hash: str) -> bool:
        with self._lock:
            n = self._db.execute("DELETE FROM entries WHERE hash=?", (entry_hash,)).rowcount
            self._db.commit()
        return n > 0

    def clear(self) -> int:
        """Remove EVERY entry (the UI asks for confirmation first). Returns how many were removed."""
        with self._lock:
            self._hits.clear()
            n = self._db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            self._db.execute("DELETE FROM entries")
            self._db.commit()
            try:
                self._db.execute("VACUUM")                 # give the disk space back
            except sqlite3.DatabaseError:
                pass
        return n

    # ---- export --------------------------------------------------------------
    def export_json(self, path: str | Path) -> int:
        entries = self._all()
        payload = {
            "format": FORMAT_NAME, "version": SCHEMA_VERSION,
            "exported_at": time.time(),
            "entries": [{k: v for k, v in asdict(e).items() if k != "hash"} for e in entries],
        }
        _atomic_write(Path(path), json.dumps(payload, ensure_ascii=False, indent=1))
        return len(entries)

    def export_sqlite(self, path: str | Path) -> int:
        path = Path(path)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.unlink(missing_ok=True)
        with TranslationMemory(tmp) as out:
            for e in self._all():
                out._insert_raw(e)
            out._db.commit()
        tmp.replace(path)
        return self.count()

    def _all(self) -> list[TMEntry]:
        with self._lock:
            self._flush_hits()
            return [_row(r) for r in self._db.execute(f"SELECT {_COLS} FROM entries ORDER BY created_at")]

    def _insert_raw(self, e: TMEntry) -> None:
        self._db.execute(f"INSERT OR REPLACE INTO entries ({_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (e.hash, e.source, e.translation, e.src_lang, e.tgt_lang, e.engine, e.model,
                          e.created_at, e.updated_at, int(e.manual), e.hits))

    # ---- import --------------------------------------------------------------
    def import_file(self, path: str | Path, *, prefer: str = "keep") -> ImportStats:
        """Merge a shared bank (.json or .sqlite). ``prefer``: 'keep' existing or 'newer'."""
        path = Path(path)
        if not path.is_file():
            raise TMError(f"فایل پیدا نشد: {path}")
        with open(path, "rb") as f:
            head = f.read(16)
        if head.startswith(b"SQLite format 3"):
            rows = self._read_sqlite(path)
        else:
            rows = self._read_json(path)
        return self._merge(rows, prefer)

    @staticmethod
    def _read_json(path: Path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TMError(f"فایل بانک ترجمه معتبر نیست: {exc}") from exc
        if not isinstance(data, dict) or data.get("format") != FORMAT_NAME:
            raise TMError("این فایل بانک ترجمه‌ی Transia نیست.")
        if int(data.get("version", 0)) > SCHEMA_VERSION:
            raise TMError("این بانک با نسخه‌ی جدیدتری از Transia ساخته شده است.")
        entries = data.get("entries")
        if not isinstance(entries, list):
            raise TMError("ساختار فایل خراب است.")
        yield from entries

    @staticmethod
    def _read_sqlite(path: Path):
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            db.row_factory = sqlite3.Row
            try:
                for r in db.execute("SELECT * FROM entries"):
                    yield dict(r)
            finally:
                db.close()
        except sqlite3.DatabaseError as exc:
            raise TMError(f"بانک SQLite معتبر نیست: {exc}") from exc

    def _merge(self, rows, prefer: str) -> ImportStats:
        try:
            return self._merge_rows(rows, prefer)
        except Exception:
            with self._lock:
                self._db.rollback()      # a half-read/corrupt file must not leave partial data
            raise

    def _merge_rows(self, rows, prefer: str) -> ImportStats:
        st, now = ImportStats(), time.time()
        with self._lock:
            for r in rows:
                try:
                    src, tr = clean_display(str(r["source"])), clean_display(str(r["translation"]), keep_zwnj=True)
                    sl, tl = str(r["src_lang"]).strip(), str(r["tgt_lang"]).strip()
                except (KeyError, TypeError):
                    st.invalid += 1
                    continue
                if not (src and tr and sl and tl) or len(src) > 2000 or len(tr) > 4000:
                    st.invalid += 1
                    continue
                h = text_hash(src, sl, tl)
                cur = self._db.execute("SELECT translation, manual, updated_at FROM entries WHERE hash=?",
                                       (h,)).fetchone()
                in_manual = bool(r.get("manual", 0))
                in_updated = _num(r.get("updated_at"), now)
                if cur is None:
                    self._db.execute(
                        f"INSERT INTO entries ({_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,0)",
                        (h, src, tr, sl, tl, str(r.get("engine", "")), str(r.get("model", "")),
                         _num(r.get("created_at"), now), in_updated, int(in_manual)))
                    st.added += 1
                    continue
                old_tr, old_manual, old_updated = cur
                better = (in_manual and not old_manual) or (
                    prefer == "newer" and not old_manual and in_updated > old_updated)
                if better and old_tr != tr:
                    self._db.execute(
                        "UPDATE entries SET translation=?, engine=?, model=?, updated_at=?, manual=? WHERE hash=?",
                        (tr, str(r.get("engine", "")), str(r.get("model", "")), in_updated, int(in_manual), h))
                    st.updated += 1
                else:
                    st.skipped += 1
            self._db.commit()
        return st


def _num(v, default: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


_SLUG = re.compile(r"[^\w\-]+", re.UNICODE)


class BankManager:
    """One bank per game (``banks/<slug>.sqlite``) plus a shared ``_global`` bank."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._open: dict[str, TranslationMemory] = {}
        self._lock = threading.Lock()

    @staticmethod
    def slug(game: str) -> str:
        s = _SLUG.sub("-", (game or "").strip()).strip("-").lower()
        return s[:60] or "_global"

    def open(self, game: str = "") -> TranslationMemory:
        s = self.slug(game)
        with self._lock:
            if s not in self._open:
                self._open[s] = TranslationMemory(self.root / f"{s}.sqlite", name=game or "global")
            return self._open[s]

    def delete(self, game: str) -> bool:
        """Delete a game's bank file (closing it first). The shared bank cannot be deleted this way."""
        slug = self.slug(game)
        if slug == "_global":
            return False
        with self._lock:
            tm = self._open.pop(slug, None)
            if tm is not None:
                tm.close()
        removed = False
        for suffix in (".sqlite", ".sqlite-wal", ".sqlite-shm"):
            f = self.root / f"{slug}{suffix}"
            if f.exists():
                f.unlink()
                removed = removed or suffix == ".sqlite"
        return removed

    def display_name(self, slug: str) -> str:
        """The game name a bank was created with (stored inside the file); falls back to the file name."""
        f = self.root / f"{slug}.sqlite"
        try:
            db = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
            try:
                row = db.execute("SELECT value FROM meta WHERE key='name'").fetchone()
            finally:
                db.close()
            return row[0] if row and row[0] else slug
        except sqlite3.Error:
            return slug

    def list_banks(self) -> list[str]:
        return sorted(p.stem for p in self.root.glob("*.sqlite"))

    def close_all(self) -> None:
        with self._lock:
            for tm in self._open.values():
                tm.close()
            self._open.clear()
