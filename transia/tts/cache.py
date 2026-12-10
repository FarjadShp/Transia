"""Audio cache (hash of engine+voice+rate+style+text -> file) with size-based eviction, plus a temp area for uncached audio."""
from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
from pathlib import Path

from .base import Audio


def cache_key(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:40]


class AudioCache:
    def __init__(self, root: str | Path, max_mb: int = 64):
        self.root = Path(root)
        self.max_bytes = max(1, int(max_mb)) * 1024 * 1024

    @property
    def cache_dir(self) -> Path:
        return self.root / "cache"

    @property
    def tmp_dir(self) -> Path:
        return self.root / "tmp"

    def get(self, key: str) -> Path | None:
        d = self.cache_dir
        if not d.is_dir():
            return None
        for ext in (".wav", ".mp3"):
            p = d / f"{key}{ext}"
            if p.is_file() and p.stat().st_size > 0:
                try:
                    os.utime(p)                                  # recently used -> evicted last
                except OSError:
                    pass
                return p
        return None

    def put(self, key: str, audio: Audio) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        final = self.cache_dir / f"{key}{audio.ext}"
        fd, tmp = tempfile.mkstemp(dir=self.cache_dir, suffix=".part")
        with os.fdopen(fd, "wb") as f:
            f.write(audio.data)
        os.replace(tmp, final)
        self.evict()
        return final

    def temp_file(self, audio: Audio) -> Path:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        p = self.tmp_dir / f"{uuid.uuid4().hex}{audio.ext}"
        p.write_bytes(audio.data)
        return p

    def evict(self) -> None:
        files = self._files()
        total = sum(s for _, s, _ in files)
        for p, size, _ in sorted(files, key=lambda t: t[2]):     # oldest first
            if total <= self.max_bytes:
                break
            try:
                p.unlink()
                total -= size
            except OSError:
                pass

    def _files(self) -> list[tuple[Path, int, float]]:
        out = []
        if self.cache_dir.is_dir():
            for p in self.cache_dir.iterdir():
                try:
                    st = p.stat()
                    if p.is_file():
                        out.append((p, st.st_size, st.st_mtime))
                except OSError:
                    pass
        return out

    def size(self) -> int:
        return sum(s for _, s, _ in self._files())

    def clear(self) -> int:
        n = 0
        for p, _, _ in self._files():
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
        return n

    def clean_tmp(self) -> None:
        if self.tmp_dir.is_dir():
            for p in self.tmp_dir.iterdir():
                try:
                    p.unlink()
                except OSError:
                    pass

    def discard_temp(self, path: Path | None) -> None:
        """Delete a temp file (never a cache file)."""
        if path is not None and path.parent == self.tmp_dir:
            try:
                path.unlink()
            except OSError:
                pass
