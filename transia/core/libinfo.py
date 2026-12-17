"""Single source of truth for the technology list shown in the About page.

Versions, licences and home pages are read from the installed packages' own metadata, so the page cannot drift
from what is really installed. Optional engines are listed as active only when they are actually installed.
"""
from __future__ import annotations

import re
import struct
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path


@dataclass(frozen=True)
class Lib:
    name: str
    dists: tuple[str, ...]              # distribution names to look for, first installed wins
    purpose: str
    license: str                        # fallback when the metadata has none
    home: str
    platform: str = ""                  # "win32": only needed there
    optional: bool = False              # optional: listed only when installed
    note: str = ""


LIBS: list[Lib] = [
    Lib("PySide6 (Qt 6)", ("PySide6", "PySide6_Essentials"), "رابط کاربری، پنجره‌ی نمایش ترجمه و پخش صدا (QtMultimedia)", "LGPL-3.0 / GPL", "https://doc.qt.io/qtforpython-6/"),
    Lib("RapidOCR + مدل‌های PP-OCR", ("rapidocr_onnxruntime", "rapidocr-onnxruntime"), "تشخیص متن روی صفحه (OCR)، کاملاً محلی", "Apache-2.0", "https://github.com/RapidAI/RapidOCR"),
    Lib("ONNX Runtime (CPU / DirectML)", ("onnxruntime-directml", "onnxruntime-gpu", "onnxruntime"), "اجرای مدل‌های OCR (و Piper) روی CPU یا کارت گرافیک", "MIT", "https://onnxruntime.ai"),
    Lib("OpenCV (headless)", ("opencv-python-headless", "opencv-python"), "پردازش تصویر", "Apache-2.0", "https://opencv.org"),
    Lib("NumPy", ("numpy",), "محاسبات عددی و مقایسه‌ی تصویر", "BSD-3-Clause", "https://numpy.org"),
    Lib("windows-capture", ("windows-capture", "windows_capture"), "ضبط تصویر پنجره و صفحه (Windows Graphics Capture / DXGI)", "MIT", "https://github.com/NiiightmareXD/windows-capture", platform="win32"),
    Lib("mss", ("mss",), "ضبط تصویر صفحه (روش جایگزین)", "MIT", "https://github.com/BoboTiG/python-mss"),
    Lib("Requests", ("requests",), "ارتباط با سرویس‌های ترجمه، صدا و بررسی نسخه‌ی GitHub", "Apache-2.0", "https://requests.readthedocs.io"),
    Lib("RapidFuzz", ("rapidfuzz",), "مقایسه‌ی سریع متن‌ها", "MIT", "https://github.com/rapidfuzz/RapidFuzz"),
    Lib("Pillow", ("pillow", "Pillow"), "وابستگی OCR (تصویر)", "MIT-CMU", "https://python-pillow.org"),
    Lib("Shapely", ("shapely", "Shapely"), "وابستگی OCR (هندسه)", "BSD-3-Clause", "https://shapely.readthedocs.io"),
    Lib("pyclipper", ("pyclipper",), "وابستگی OCR (برش چندضلعی)", "MIT", "https://github.com/fonttools/pyclipper"),
    Lib("PyYAML", ("PyYAML", "pyyaml"), "وابستگی OCR (پیکربندی)", "MIT", "https://pyyaml.org"),
    # optional speech engines (installed by the user; see requirements-tts.txt)
    Lib("edge-tts", ("edge-tts", "edge_tts"), "موتور صوتی «Microsoft Edge TTS» (استودیوی گفتار)", "LGPL-3.0", "https://github.com/rany2/edge-tts", optional=True,
        note="سرویس آنلاین و غیررسمی؛ نیازمند اینترنت"),
]

FONT_LIB = Lib("فونت وزیر (Vazirmatn)", (), "فونت رابط کاربری و ترجمه", "SIL OFL 1.1", "https://github.com/rastikerdar/vazirmatn")

# built by the Transia project itself (not third-party code)
INTERNAL = [
    ("استودیوی گفتار (Speech Studio)", "رابط مشترک موتورهای صوتی، صف و لغو درخواست‌ها، کش صدا؛ مستقل از موتور ترجمه"),
    ("مدیریت مدل‌های آفلاین", "فهرست رسمی مدل‌های Piper، دانلود قابل ادامه با بررسی MD5، حذف مدل، نگهداری MODEL_CARD کنار هر مدل؛ مدل‌ها خارج از پوشه‌ی نصب ذخیره می‌شوند"),
    ("نصب‌کننده و پل Piper", "دانلود قابل ادامه و تأییدشده‌ی Python قابل‌حمل و Piper به پوشه‌ی داده‌ها و اجرای آن در یک فرایند جدا و پایدار؛ هیچ‌چیز از Piper داخل خود Transia نیست"),
    ("پل‌های موتور صوتی", "Azure Speech، Gemini TTS و OpenAI TTS از طریق REST (بدون کتابخانه‌ی اضافه)؛ Windows SAPI از طریق PowerShell؛ eSpeak NG به‌صورت برنامه‌ی خارجی"),
    ("به‌روزرسانی فهرست مدل‌های Gemini و OpenAI", "خواندن فهرست مدل‌ها با API رسمی و کلید خود کاربر (فقط با فشردن دکمه)؛ فهرست قبلی هرگز حذف نمی‌شود؛ مدل جدید بدون تأیید کاربر انتخاب نمی‌شود"),
    ("بررسی نسخه‌ی GitHub", "خواندن فهرست Releases مخزن رسمی با مقایسه‌ی SemVer؛ هیچ فایلی دانلود یا اجرا نمی‌شود"),
    ("بانک ترجمه، پروفایل‌ها، رانر زنده و پوشش زیرنویس", "هسته‌ی اصلی Transia"),
]

SERVICES = [
    ("Google Translate / Yandex Translate", "ترجمه‌ی آنلاین (اختیاری)"),
    ("DeepL / Microsoft Translator", "ترجمه‌ی آنلاین، بدون کلید (غیررسمی) یا با API رسمی (اختیاری)"),
    ("Google Gemini API / OpenAI API", "ترجمه‌ی هوش مصنوعی (اختیاری) و گفتار (Gemini TTS و OpenAI TTS)"),
    ("Microsoft Edge TTS / Azure Speech", "گفتار آنلاین (اختیاری)"),
    ("GitHub (api.github.com)", "بررسی نسخه‌ی جدید"),
    ("Hugging Face (rhasspy/piper-voices)", "فهرست و فایل مدل‌های Piper؛ فقط پس از درخواست کاربر"),
]


@dataclass
class LibRow:
    lib: Lib
    version: str
    license: str
    home: str
    installed: bool


def _find(dists: tuple[str, ...]):
    for d in dists:
        try:
            return d, metadata.metadata(d), metadata.version(d)
        except metadata.PackageNotFoundError:
            continue
        except Exception:                       # damaged metadata: treat as not installed
            continue
    return None


def _license(md, fallback: str) -> str:
    for key in ("License-Expression", "License"):
        v = (md.get(key) or "").strip()
        if v and "\n" not in v and len(v) <= 80 and v.upper() != "UNKNOWN":
            return v
    for c in md.get_all("Classifier") or []:
        if c.startswith("License ::"):
            return c.split("::")[-1].strip()
    return fallback


def _home(md, fallback: str) -> str:
    for key in ("Home-page",):
        v = (md.get(key) or "").strip()
        if v.startswith("http"):
            return v
    for pu in md.get_all("Project-URL") or []:
        label, _, url = pu.partition(",")
        if label.strip().lower() in ("homepage", "home", "source", "repository") and url.strip().startswith("http"):
            return url.strip()
    return fallback


def collect() -> tuple[list[LibRow], list[Lib]]:
    """-> (installed and in use, required-but-missing in THIS environment). Optional libraries that are not installed are not listed."""
    rows, missing = [], []
    for lib in LIBS:
        found = _find(lib.dists)
        if found is None:
            if not lib.optional:
                missing.append(lib)
            continue
        _, md, ver = found
        rows.append(LibRow(lib, ver, _license(md, lib.license), _home(md, lib.home), True))
    return rows, missing


def font_version(font_path: Path) -> str:
    """Version string from the TTF 'name' table (nameID 5). Empty when unreadable."""
    try:
        data = font_path.read_bytes()
        n_tables = struct.unpack(">H", data[4:6])[0]
        for i in range(n_tables):
            tag, _, off, length = struct.unpack(">4sIII", data[12 + 16 * i:28 + 16 * i])
            if tag == b"name":
                _, count, str_off = struct.unpack(">HHH", data[off:off + 6])
                for j in range(count):
                    pid, eid, _lid, nid, ln, so = struct.unpack(">HHHHHH", data[off + 6 + 12 * j:off + 18 + 12 * j])
                    if nid == 5:
                        raw = data[off + str_off + so: off + str_off + so + ln]
                        s = raw.decode("utf-16-be" if pid in (0, 3) else "latin-1", "ignore")
                        m = re.search(r"\d+(?:\.\d+)+", s)
                        return m.group(0) if m else s.strip()
    except Exception:
        pass
    return ""


def piper_runtime_rows(info: dict | None) -> list[tuple[str, str, str, str]]:
    """(name, version, licence, source) of the optional, downloaded Piper runtime. Versions come from what is really installed."""
    from ..tts import piper_lock as lk
    if not info:
        return []
    rows = [("Piper TTS", str(info.get("piper", "")), lk.PIPER_LICENSE, lk.PIPER_SOURCE),
            ("Python (embeddable)", str(info.get("python", "")), lk.PYTHON["license"], lk.PYTHON["home"]),
            ("ONNX Runtime", str(info.get("onnxruntime", "")), "MIT", "https://onnxruntime.ai"),
            ("NumPy", str(info.get("numpy", "")), "BSD-3-Clause", "https://numpy.org")]
    return rows
