"""Offline voice-model manager (Piper).

* nothing is downloaded unless the user asks for it; models live in ``<data>/tts/models/piper`` (never in the install folder);
* the catalogue comes from the OFFICIAL Piper voice manifest, so only voices that really exist (with size and checksum) are listed;
* downloads are resumable (HTTP Range), verified (size + MD5 from the manifest) and can be paused / cancelled / deleted.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

MANIFEST_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/voices.json"
FILES_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
CARD_BASE = "https://huggingface.co/rhasspy/piper-voices/blob/main/"
_KEY = re.compile(r"^[A-Za-z0-9_\-]{3,80}$")
_CHUNK = 256 * 1024


class ModelError(Exception):
    pass


@dataclass
class CatalogEntry:
    key: str                       # e.g. "fa_IR-amir-medium"
    name: str
    family: str                    # "fa"
    locale: str                    # "fa_IR"
    quality: str
    num_speakers: int
    files: dict                    # relative path -> {"size_bytes": int, "md5_digest": str}
    card_path: str = ""
    card_meta: dict | None = None

    @property
    def size(self) -> int:
        return sum(int(f.get("size_bytes", 0)) for f in self.files.values() if not f.get("_card"))

    def file_for(self, suffix: str) -> str | None:
        return next((p for p in self.files if p.endswith(suffix)), None)


@dataclass
class InstalledModel:
    key: str
    name: str
    family: str
    locale: str
    quality: str
    onnx: Path
    config: Path
    size: int


@dataclass
class Progress:
    key: str
    done: int = 0
    total: int = 0
    state: str = "idle"            # idle | running | paused | done | error | cancelled
    error: str = ""


class _Job:
    def __init__(self, entry: CatalogEntry):
        self.entry, self.progress = entry, Progress(entry.key, 0, entry.size)
        self.stop = threading.Event()          # pause
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None


class PiperModelManager:
    def __init__(self, models_dir: str | Path, *, manifest_url: str = MANIFEST_URL, files_base: str = FILES_BASE,
                 card_base: str = CARD_BASE, session=None, on_progress: Callable[[Progress], None] | None = None,
                 runtime_ready: Callable[[], bool] | None = None):
        self.root = Path(models_dir) / "piper"
        self.manifest_url, self.files_base, self.card_base = manifest_url, files_base, card_base
        self._session = session or requests.Session()
        self.on_progress = on_progress or (lambda p: None)
        self._runtime_ready = runtime_ready or (lambda: False)
        self._jobs: dict[str, _Job] = {}
        self._lock = threading.Lock()

    # ---- catalogue ----------------------------------------------------------------------------------------------
    @property
    def _catalog_file(self) -> Path:
        return self.root / "_catalog.json"

    def fetch_catalog(self, family: str = "fa", refresh: bool = True) -> tuple[list[CatalogEntry], str]:
        """-> (entries, note). Network first; the last downloaded manifest is the offline fallback (and says so)."""
        note = ""
        raw = None
        if refresh:
            try:
                r = self._session.get(self.manifest_url, timeout=(6, 40))
                r.raise_for_status()
                raw = r.json()
                self.root.mkdir(parents=True, exist_ok=True)
                self._catalog_file.write_text(json.dumps({"fetched": time.time(), "voices": raw}), encoding="utf-8")
            except (requests.RequestException, ValueError) as exc:
                note = f"فهرست رسمی مدل‌ها از اینترنت دریافت نشد ({type(exc).__name__})."
        if raw is None:
            try:
                saved = json.loads(self._catalog_file.read_text(encoding="utf-8"))
                raw = saved["voices"]
                note += " فهرست آخرین دریافت موفق نمایش داده می‌شود." if note else ""
            except (OSError, ValueError, KeyError):
                return [], note or "فهرست مدل‌ها هنوز دریافت نشده است."
        return self._parse(raw, family), note

    def _parse(self, raw: dict, family: str) -> list[CatalogEntry]:
        out = []
        for key, v in (raw or {}).items():
            try:
                lang = v.get("language", {})
                if lang.get("family") != family or not _KEY.match(key):
                    continue
                files = {p: m for p, m in v.get("files", {}).items() if isinstance(m, dict)}
                onnx = [p for p in files if p.endswith(".onnx")]
                cfg = [p for p in files if p.endswith(".onnx.json")]
                if len(onnx) != 1 or len(cfg) != 1:
                    continue                                        # incomplete entry: not downloadable -> not shown
                if not all(files[p].get("size_bytes") and files[p].get("md5_digest") for p in onnx + cfg):
                    continue
                keep = {p: files[p] for p in onnx + cfg}
                card = next((p for p in files if p.endswith("MODEL_CARD")), "")
                out.append(CatalogEntry(key, str(v.get("name", key)), family, str(lang.get("code", "")), str(v.get("quality", "")),
                                        int(v.get("num_speakers", 1) or 1), keep, card, files.get(card) if card else None))
            except (AttributeError, TypeError, ValueError):
                continue
        return sorted(out, key=lambda e: (e.name.lower(), e.quality))

    def model_card(self, entry: CatalogEntry) -> str:
        """Text of the model's own card (it states the licence and the data the voice was trained on)."""
        if not entry.card_path:
            raise ModelError("برای این مدل کارت مجوز منتشر نشده است.")
        local = self.root / entry.key / "MODEL_CARD"
        if local.is_file():
            return local.read_text(encoding="utf-8", errors="replace")[:20000]
        try:
            r = self._session.get(self.card_base.replace("/blob/", "/resolve/") + entry.card_path, timeout=(6, 20))
            r.raise_for_status()
            return r.text[:20000]
        except requests.RequestException as exc:
            raise ModelError(f"دریافت کارت مدل ممکن نشد ({type(exc).__name__}).") from None

    def card_url(self, entry: CatalogEntry) -> str:
        return self.card_base + entry.card_path if entry.card_path else ""

    # ---- installed ----------------------------------------------------------------------------------------------------
    def installed(self) -> list[InstalledModel]:
        out = []
        if not self.root.is_dir():
            return out
        for d in sorted(self.root.iterdir()):
            meta = d / "meta.json"
            if not (d.is_dir() and meta.is_file() and _KEY.match(d.name)):
                continue
            try:
                m = json.loads(meta.read_text(encoding="utf-8"))
                onnx, cfg = d / m["onnx"], d / m["config"]
                if onnx.is_file() and cfg.is_file():
                    out.append(InstalledModel(d.name, m.get("name", d.name), m.get("family", ""), m.get("locale", ""), m.get("quality", ""),
                                              onnx, cfg, onnx.stat().st_size + cfg.stat().st_size))
            except (OSError, ValueError, KeyError):
                continue
        return out

    def get_installed(self, key: str) -> InstalledModel | None:
        return next((m for m in self.installed() if m.key == key), None)

    def disk_usage(self) -> int:
        n = 0
        if self.root.is_dir():
            for p in self.root.rglob("*"):
                try:
                    if p.is_file() and p.name != "_catalog.json":
                        n += p.stat().st_size
                except OSError:
                    pass
        return n

    def delete(self, key: str) -> None:
        if not _KEY.match(key):
            raise ModelError("شناسه‌ی مدل نامعتبر است.")
        with self._lock:
            job = self._jobs.get(key)
        if job and job.progress.state == "running":
            raise ModelError("ابتدا دانلود این مدل را متوقف کنید.")
        shutil.rmtree(self.root / key, ignore_errors=True)
        with self._lock:
            self._jobs.pop(key, None)

    # ---- compatibility ----------------------------------------------------------------------------------------------------
    def piper_available(self) -> bool:
        """Is the private Piper runtime installed? (Transia itself never imports Piper.)"""
        return bool(self._runtime_ready())

    def check_compat(self, entry: CatalogEntry) -> tuple[bool, str]:
        """Can this model be downloaded AND used here? (message in Persian, shown before the download)"""
        self.root.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(self.root).free
        if free < entry.size * 1.3 + 50 * 1024 * 1024:
            return False, "فضای خالی دیسک برای دریافت این مدل کافی نیست."
        if not self.piper_available():
            return True, "مدل قابل دریافت است، اما برای استفاده باید موتور Piper (piper-tts) هم از همین صفحه نصب شود."
        return True, "سازگار"

    # ---- download -----------------------------------------------------------------------------------------------------
    def progress(self, key: str) -> Progress | None:
        job = self._jobs.get(key)
        return job.progress if job else None

    def start(self, entry: CatalogEntry) -> Progress:
        """Start (or resume) the download of one model in a background thread."""
        if not _KEY.match(entry.key):
            raise ModelError("شناسه‌ی مدل نامعتبر است.")
        ok, msg = self.check_compat(entry)
        if not ok:
            raise ModelError(msg)
        with self._lock:
            job = self._jobs.get(entry.key)
            if job and job.thread and job.thread.is_alive():
                return job.progress
            job = _Job(entry)
            self._jobs[entry.key] = job
            job.progress.state = "running"
            job.thread = threading.Thread(target=self._run, args=(job,), name=f"transia-model-{entry.key}", daemon=True)
            job.thread.start()
        return job.progress

    def pause(self, key: str) -> None:
        job = self._jobs.get(key)
        if job:
            job.stop.set()

    def cancel(self, key: str) -> None:
        job = self._jobs.get(key)
        if job:
            job.cancel.set()
            job.stop.set()
        else:
            shutil.rmtree(self.root / key, ignore_errors=True)

    def wait(self, key: str, timeout: float = 30) -> None:
        job = self._jobs.get(key)
        if job and job.thread:
            job.thread.join(timeout)

    def _emit(self, job: _Job) -> None:
        try:
            self.on_progress(job.progress)
        except Exception:
            pass

    def _run(self, job: _Job) -> None:
        e, p = job.entry, job.progress
        d = self.root / e.key
        try:
            d.mkdir(parents=True, exist_ok=True)
            p.done = sum((d / (Path(rel).name + ".part")).stat().st_size if (d / (Path(rel).name + ".part")).exists() else
                         ((d / Path(rel).name).stat().st_size if (d / Path(rel).name).exists() else 0) for rel in e.files)
            for rel, meta in e.files.items():
                name = Path(rel).name
                if (d / name).is_file() and (d / name).stat().st_size == int(meta["size_bytes"]) and self._md5(d / name) == meta["md5_digest"]:
                    continue
                self._fetch(job, rel, meta, d / (name + ".part"), d / name)
                if job.stop.is_set():
                    break
            if job.cancel.is_set():
                shutil.rmtree(d, ignore_errors=True)
                p.state, p.done = "cancelled", 0
            elif job.stop.is_set():
                p.state = "paused"
            else:
                self._save_card(e, d)
                onnx = Path(e.file_for(".onnx")).name
                cfg = Path(e.file_for(".onnx.json")).name
                (d / "meta.json").write_text(json.dumps({"name": e.name, "family": e.family, "locale": e.locale, "quality": e.quality,
                                                         "onnx": onnx, "config": cfg, "source": self.files_base,
                                                         "installed_at": time.time(), "card": self.card_url(e)}), encoding="utf-8")
                p.state = "done"
        except ModelError as exc:
            p.state, p.error = "error", str(exc)
        except (OSError, requests.RequestException) as exc:
            p.state, p.error = "error", f"دریافت مدل ناموفق بود ({type(exc).__name__}). می‌توانید دوباره ادامه دهید."
        self._emit(job)

    def _save_card(self, e: CatalogEntry, d: Path) -> None:
        """The model card (licence and training data) is stored WITH the model. Not fatal if it cannot be fetched."""
        if not e.card_path or (d / "MODEL_CARD").is_file():
            return
        try:
            r = self._session.get(self.files_base + e.card_path, timeout=(6, 20))
            r.raise_for_status()
            (d / "MODEL_CARD").write_bytes(r.content[:200000])
        except (requests.RequestException, OSError):
            pass

    def _fetch(self, job: _Job, rel: str, meta: dict, part: Path, final: Path) -> None:
        url = self.files_base + rel
        if not url.startswith(self.files_base) or ".." in rel:
            raise ModelError("نشانی فایل مدل معتبر نیست.")
        size = int(meta["size_bytes"])
        have = part.stat().st_size if part.exists() else 0
        if have > size:
            part.unlink()
            have = 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        with self._session.get(url, headers=headers, stream=True, timeout=(8, 30)) as r:
            if r.status_code == 416:                           # already complete on disk
                have = size
            else:
                r.raise_for_status()
                if have and r.status_code != 206:              # server ignored Range: start over
                    have = 0
                    job.progress.done = max(0, job.progress.done - part.stat().st_size)
                mode = "ab" if have else "wb"
                with open(part, mode) as f:
                    for chunk in r.iter_content(_CHUNK):
                        if job.stop.is_set():
                            return
                        f.write(chunk)
                        job.progress.done += len(chunk)
                        job.progress.state = "running"
                        self._emit(job)
        if part.stat().st_size != size or self._md5(part) != meta["md5_digest"]:
            part.unlink(missing_ok=True)
            job.progress.done = 0
            raise ModelError("فایل دریافت‌شده با مشخصات رسمی (حجم/MD5) نمی‌خواند و حذف شد. دوباره تلاش کنید.")
        part.replace(final)

    @staticmethod
    def _md5(path: Path) -> str:
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
