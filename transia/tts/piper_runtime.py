"""Optional Piper runtime: a private, portable Python + piper-tts, downloaded ONLY when the user asks.

Nothing of it is part of Transia or of its build. Everything lives in ``<data>/tts/runtime/piper`` and is independent of the
user's Python and of Transia's own packages (in particular of its ONNX Runtime).

Layout:  python/            python.org embeddable Python (3.12) with ``Lib/site-packages`` filled from the pinned wheels
         _dl/               verified downloads while installing (removed afterwards)
         runtime.json       written LAST: "installed" means this file exists and the files verify
         piper_worker.py    the worker script (written from source embedded in Transia)
Licences: Piper is GPL-3.0-or-later (its licence files stay inside the wheels' dist-info).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import requests

from . import piper_lock as lock

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CHUNK = 256 * 1024


class RuntimeError_(Exception):
    """Install/verify problem with a message meant for the user."""


@dataclass
class RtProgress:
    state: str = "idle"          # idle | running | paused | done | error | cancelled
    step: str = ""
    done: int = 0
    total: int = 0
    error: str = ""


def _hash(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    """Extract a zip refusing any member that would land outside ``dest`` (zip-slip)."""
    root = dest.resolve()
    for info in zf.infolist():
        target = (dest / info.filename).resolve()
        if root != target and root not in target.parents:
            raise RuntimeError_("فایل فشرده‌ی دانلودشده مسیر نامعتبر دارد و رد شد.")
    zf.extractall(dest)


class RuntimeManager:
    def __init__(self, root: str | Path, *, python=None, wheels=None, session=None, on_progress=None, smoke=True):
        self.root = Path(root)
        self.python_spec = python or lock.PYTHON
        self.wheels = list(wheels if wheels is not None else lock.WHEELS)
        self._session = session or requests.Session()
        self.on_progress = on_progress or (lambda p: None)
        self.smoke = smoke
        self.progress = RtProgress()
        self._stop = threading.Event()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # ---- paths / state ------------------------------------------------------------------------------------------------------
    @property
    def python_exe(self) -> Path:
        return self.root / "python" / "python.exe"

    @property
    def worker_path(self) -> Path:
        return self.root / "piper_worker.py"

    @property
    def marker(self) -> Path:
        return self.root / "runtime.json"

    @property
    def total_size(self) -> int:
        return int(self.python_spec["size"]) + sum(int(w["size"]) for w in self.wheels)

    def info(self) -> dict | None:
        try:
            d = json.loads(self.marker.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else None
        except (OSError, ValueError):
            return None

    def is_installed(self) -> bool:
        """Cheap check (no process started): marker + interpreter + the piper package folder are there."""
        d = self.info()
        sp = self.root / "python" / "Lib" / "site-packages"
        return bool(d and self.python_exe.is_file() and ((sp / "piper_tts").is_dir() or (sp / "piper").is_dir()))

    def disk_usage(self) -> int:
        n = 0
        if self.root.is_dir():
            for p in self.root.rglob("*"):
                try:
                    if p.is_file():
                        n += p.stat().st_size
                except OSError:
                    pass
        return n

    def status_text(self) -> str:
        d = self.info()
        if self.progress.state == "running":
            return "در حال دانلود/نصب…"
        if self.is_installed():
            return (f"نصب‌شده — Piper {d.get('piper', '?')} · Python {d.get('python', '?')} · onnxruntime {d.get('onnxruntime', '?')} "
                    f"({self.disk_usage() / 1048576:.0f} MB)")
        if self.root.exists() and (self.root / "_dl").exists() and any((self.root / "_dl").iterdir()):
            return "نیمه‌کاره — دانلودهای قبلی نگه داشته شده و ادامه می‌یابند"
        if d is not None or self.python_exe.exists():
            return "ناقص یا خراب — «نصب مجدد» را بزنید"
        return "نصب نشده"

    # ---- verify -----------------------------------------------------------------------------------------------------------------
    def verify(self) -> tuple[bool, str]:
        """Does the installed runtime really start? (runs ``python -c "import piper"``; takes a few seconds)"""
        if not self.is_installed():
            return False, "Piper نصب نیست یا فایل‌هایش ناقص است."
        try:
            r = subprocess.run([str(self.python_exe), "-c", "import onnxruntime, numpy; import piper_tts"], capture_output=True, timeout=90,
                               cwd=str(self.root), creationflags=_NO_WINDOW)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"اجرای Python همراه Piper ممکن نشد ({type(exc).__name__})."
        if r.returncode != 0:
            return False, _explain(r.stderr.decode("utf-8", "replace"))
        return True, "سالم — Piper قابل اجرا است."

    # ---- install --------------------------------------------------------------------------------------------------------------------
    def start_install(self) -> RtProgress:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return self.progress
            self._stop.clear()
            self._cancel.clear()
            self.progress = RtProgress("running", "آماده‌سازی", 0, self.total_size)
            self._thread = threading.Thread(target=self._run, name="transia-piper-install", daemon=True)
            self._thread.start()
        return self.progress

    def pause(self) -> None:
        self._stop.set()

    def cancel(self) -> None:
        self._cancel.set()
        self._stop.set()

    def wait(self, timeout: float = 60) -> None:
        if self._thread:
            self._thread.join(timeout)

    def remove(self) -> None:
        if self._thread and self._thread.is_alive():
            raise RuntimeError_("ابتدا نصب در حال انجام را لغو کنید.")
        shutil.rmtree(self.root, ignore_errors=True)
        self.progress = RtProgress()

    def _emit(self) -> None:
        try:
            self.on_progress(self.progress)
        except Exception:
            pass

    def _run(self) -> None:
        p = self.progress
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            dl = self.root / "_dl"
            dl.mkdir(exist_ok=True)
            items = [(self.python_spec["name"], self.python_spec["url"], "md5", self.python_spec["md5"], int(self.python_spec["size"]))]
            items += [(w["filename"], w["url"], "sha256", w["sha256"], int(w["size"])) for w in self.wheels]
            p.done = sum(f.stat().st_size for f in dl.iterdir() if f.is_file())
            for name, url, algo, digest, size in items:
                p.step = f"دانلود {name}"
                self._download(dl / name, url, algo, digest, size)
                if self._stop.is_set():
                    break
            if self._cancel.is_set():
                shutil.rmtree(self.root, ignore_errors=True)
                p.state = "cancelled"
            elif self._stop.is_set():
                p.state = "paused"
            else:
                p.step = "نصب فایل‌ها"
                self._emit()
                self._install_files(dl, items)
                if self.smoke:
                    p.step = "آزمایش اجرا"
                    self._emit()
                    ok, msg = self._smoke()
                    if not ok:
                        self.marker.unlink(missing_ok=True)
                        raise RuntimeError_(msg)
                shutil.rmtree(dl, ignore_errors=True)
                p.state = "done"
        except RuntimeError_ as exc:
            p.state, p.error = "error", str(exc)
        except (OSError, requests.RequestException, zipfile.BadZipFile) as exc:
            p.state, p.error = "error", f"نصب Piper ناموفق بود ({type(exc).__name__}). اینترنت را بررسی کنید و دوباره امتحان کنید؛ دانلودهای سالم نگه داشته شده‌اند."
        self._emit()

    def _download(self, dest: Path, url: str, algo: str, digest: str, size: int) -> None:
        if not url.startswith(lock.ALLOWED_PREFIXES):
            raise RuntimeError_("نشانی دانلود از منابع رسمی مجاز نیست.")
        if dest.is_file() and _hash(dest, algo) == digest:
            return                                              # already downloaded and verified
        part = dest.with_name(dest.name + ".part")
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        with self._session.get(url, headers=headers, stream=True, timeout=(8, 30)) as r:
            if r.status_code == 416:
                have = -1                                       # complete already: verify below
            else:
                r.raise_for_status()
                if have and r.status_code != 206:
                    have = 0
                    self.progress.done = max(0, self.progress.done - part.stat().st_size)
                with open(part, "ab" if have else "wb") as f:
                    for chunk in r.iter_content(_CHUNK):
                        if self._stop.is_set():
                            return
                        f.write(chunk)
                        self.progress.done += len(chunk)
                        self._emit()
        if not part.is_file() or _hash(part, algo) != digest:
            part.unlink(missing_ok=True)
            raise RuntimeError_(f"فایل دانلودشده ({dest.name}) با مشخصات رسمی نمی‌خواند (خراب یا ناقص) و حذف شد؛ دوباره نصب کنید.")
        part.replace(dest)

    def _install_files(self, dl: Path, items) -> None:
        new = self.root / "_new"
        shutil.rmtree(new, ignore_errors=True)
        py = new / "python"
        with zipfile.ZipFile(dl / items[0][0]) as z:
            safe_extract(z, py)
        sp = py / "Lib" / "site-packages"
        sp.mkdir(parents=True, exist_ok=True)
        for name, *_ in items[1:]:
            with zipfile.ZipFile(dl / name) as z:
                safe_extract(z, sp)
        for pth in py.glob("python*._pth"):                      # embeddable Python: the ._pth file IS the search path
            stem = pth.name[:-len("._pth")]                     # e.g. python312
            pth.write_text(f"{stem}.zip\n.\nLib/site-packages\n", encoding="utf-8")
        shutil.rmtree(self.root / "python", ignore_errors=True)
        (new / "python").replace(self.root / "python")
        shutil.rmtree(new, ignore_errors=True)
        ver = {w["name"]: w["version"] for w in self.wheels}
        self.marker.write_text(json.dumps({"piper": ver.get("piper-tts", ""), "python": self.python_spec["version"], "onnxruntime": ver.get("onnxruntime", ""),
                                           "numpy": ver.get("numpy", ""), "installed_at": time.time(), "license": lock.PIPER_LICENSE,
                                           "source": lock.PIPER_SOURCE, "wheels": [{"file": w["filename"], "sha256": w["sha256"]} for w in self.wheels]},
                                          indent=1), encoding="utf-8")
        (self.root / "LICENSE-INFO.txt").write_text(
            f"Piper TTS {ver.get('piper-tts', '')} is licensed {lock.PIPER_LICENSE}.\nSource code: {lock.PIPER_SOURCE}\n"
            f"Installed from PyPI wheels (see runtime.json for names and SHA-256). Each package's own licence text is in its *.dist-info folder\n"
            f"under python/Lib/site-packages. Python {self.python_spec['version']} (PSF licence) from {self.python_spec['home']}\n", encoding="utf-8")

    def _smoke(self) -> tuple[bool, str]:
        ok, msg = self.verify()
        return ok, msg


def _explain(stderr: str) -> str:
    tail = " ".join(stderr.strip().splitlines()[-3:])[:300]
    if "DLL load failed" in stderr or "VCRUNTIME" in stderr or "MSVCP" in stderr:
        return "Piper اجرا نشد: «Microsoft Visual C++ Redistributable 2015-2022 (x64)» روی ویندوز لازم است. آن را از سایت مایکروسافت نصب کنید و دوباره امتحان کنید."
    return f"Piper پس از نصب اجرا نشد: {tail}"
