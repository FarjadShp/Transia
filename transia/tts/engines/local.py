"""Offline engines: Piper (separate process), Windows SAPI (System.Speech) and eSpeak NG.

Nothing here needs the internet or an API key. Piper needs its private runtime and a voice model, both downloaded by the user from the studio page; SAPI exists on Windows only; eSpeak NG must be installed on the machine.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from ..base import Audio, EngineError, Status, SynthRequest, TtsEngine, Voice, VoiceList
from ..models import PiperModelManager
from ..piper_proc import PiperProcess
from ..piper_runtime import RuntimeManager

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class PiperTTS(TtsEngine):
    """Piper runs in its own process with its own private Python (see ``piper_runtime``): this class only talks to it."""
    id, label, online, needs_key = "piper", "Piper TTS (آفلاین)", False, False
    persian_note = "ابتدا موتور Piper و سپس یک مدل فارسی را از همین صفحه دانلود کنید (هیچ‌چیز خودکار دانلود نمی‌شود)."

    def __init__(self, ctx):
        super().__init__(ctx)
        base = Path(ctx.models_dir).parent
        self.rt = RuntimeManager(base / "runtime" / "piper")
        self.models = PiperModelManager(Path(ctx.models_dir), runtime_ready=self.rt.is_installed)
        self.proc = PiperProcess(self.rt.python_exe, self.rt.worker_path, cwd=self.rt.root)
        self._tmp = base / "tmp"

    def status(self) -> Status:
        if not self.rt.is_installed():
            return Status(False, "موتور Piper نصب نیست؛ از بخش «مدل‌های آفلاین» نصبش کنید.")
        if not self.models.installed():
            return Status(False, "هیچ مدل Piper دانلود نشده است؛ از بخش «مدل‌های آفلاین» یک مدل بگیرید.")
        return Status(True, "آماده — آفلاین")

    def voices(self, lang: str = "fa") -> VoiceList:
        out = [Voice(m.key, f"{m.name} ({m.quality})", m.locale.replace("_", "-"), "") for m in self.models.installed() if m.family == lang]
        note = "" if out else f"هیچ مدل نصب‌شده‌ای برای زبان «{lang}» وجود ندارد."
        return VoiceList(out, note)

    def synth(self, req: SynthRequest) -> Audio:
        key = req.voice or next((m.key for m in self.models.installed() if m.family == req.lang), "")
        m = self.models.get_installed(key) if key else None
        if m is None:
            raise EngineError("مدل انتخاب‌شده‌ی Piper نصب نیست.")
        self._tmp.mkdir(parents=True, exist_ok=True)
        out = self._tmp / f"piper-{uuid.uuid4().hex}.wav"
        try:
            self.proc.synth(str(m.onnx), str(m.config), req.text, max(0.4, min(2.5, 1.0 / (1 + req.rate / 100))), str(out), cancelled=req.cancelled)
            data = out.read_bytes() if out.is_file() else b""
        finally:
            try:
                out.unlink()
            except OSError:
                pass
        if len(data) < 100:
            raise EngineError("Piper صدایی تولید نکرد.")
        return Audio(data, ".wav")

    def shutdown(self) -> None:
        self.proc.stop()

    def cache_token(self) -> str:
        return "piper"


# ---------------------------------------------------------------------------------------------------------------------------
_PS_LIST = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo } | "
            "Select-Object Name, Culture, Gender | ConvertTo-Json -Compress")
# text and voice arrive through files / environment variables, never inside the command line (no injection)
_PS_SPEAK = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
             "if ($env:TRANSIA_VOICE) { $s.SelectVoice($env:TRANSIA_VOICE) }; $s.Rate = [int]$env:TRANSIA_RATE; "
             "$s.SetOutputToWaveFile($env:TRANSIA_OUT); $t = [System.IO.File]::ReadAllText($env:TRANSIA_TEXT, [System.Text.Encoding]::UTF8); "
             "$s.Speak($t); $s.Dispose()")


def _powershell() -> str | None:
    return shutil.which("powershell") or shutil.which("pwsh") if sys.platform == "win32" else None


class WindowsSAPI(TtsEngine):
    id, label, online, needs_key = "sapi", "Windows SAPI (آفلاین)", False, False
    persian_note = "ویندوز به‌طور پیش‌فرض صدای فارسی ندارد؛ فقط صداهای واقعاً نصب‌شده نمایش داده می‌شوند."

    def status(self) -> Status:
        if sys.platform != "win32":
            return Status(False, "SAPI فقط روی ویندوز وجود دارد.")
        return Status(True, "آماده — آفلاین") if _powershell() else Status(False, "PowerShell پیدا نشد.")

    def voices(self, lang: str = "fa") -> VoiceList:
        ps = _powershell()
        if not ps:
            return VoiceList([], "SAPI در این سیستم در دسترس نیست.")
        try:
            r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", _PS_LIST], capture_output=True, timeout=25,
                               creationflags=_NO_WINDOW)
            raw = json.loads(r.stdout.decode("utf-8", "replace") or "[]")
        except (OSError, subprocess.SubprocessError, ValueError):
            return VoiceList([], "فهرست صداهای ویندوز خوانده نشد.")
        raw = [raw] if isinstance(raw, dict) else raw
        out = [Voice(v["Name"], v["Name"], str(v.get("Culture", "")).replace("_", "-"),
                     "male" if str(v.get("Gender")) in ("Male", "1") else "female" if str(v.get("Gender")) in ("Female", "2") else "")
               for v in raw if isinstance(v, dict) and v.get("Name")]
        return VoiceList(out)

    def synth(self, req: SynthRequest) -> Audio:
        ps = _powershell()
        if not ps:
            raise EngineError("PowerShell در دسترس نیست.")
        fd, txt = tempfile.mkstemp(suffix=".txt")
        out = txt + ".wav"
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(req.text)
            env = {**os.environ, "TRANSIA_VOICE": req.voice, "TRANSIA_RATE": str(max(-10, min(10, round(req.rate / 10)))),
                   "TRANSIA_OUT": out, "TRANSIA_TEXT": txt}
            r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", _PS_SPEAK], env=env, capture_output=True, timeout=60,
                               creationflags=_NO_WINDOW)
            if r.returncode != 0 or not os.path.isfile(out) or os.path.getsize(out) < 100:
                raise EngineError("ویندوز نتوانست متن را با این صدا بخواند (صدا نصب نیست یا زبان را پشتیبانی نمی‌کند).")
            return Audio(Path(out).read_bytes(), ".wav")
        except subprocess.TimeoutExpired:
            raise EngineError("مهلت SAPI تمام شد.") from None
        finally:
            for p in (txt, out):
                try:
                    os.unlink(p)
                except OSError:
                    pass


def find_espeak() -> str | None:
    for name in ("espeak-ng", "espeak"):
        p = shutil.which(name)
        if p:
            return p
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            for sub in ("eSpeak NG", "eSpeak"):
                for exe in ("espeak-ng.exe", "espeak.exe"):
                    p = Path(base) / sub / exe
                    if p.is_file():
                        return str(p)
    return None


class ESpeak(TtsEngine):
    id, label, online, needs_key = "espeak", "eSpeak NG (آفلاین)", False, False
    persian_note = "صدای فارسی eSpeak رباتیک است؛ بیشتر برای حالت اضطراری/آزمایشی مناسب است."

    def status(self) -> Status:
        return Status(True, "آماده — آفلاین") if find_espeak() else Status(False, "eSpeak NG روی این سیستم پیدا نشد (برنامه را نصب کنید).")

    def voices(self, lang: str = "fa") -> VoiceList:
        exe = find_espeak()
        if not exe:
            return VoiceList([], "eSpeak NG نصب نیست.")
        try:
            r = subprocess.run([exe, "--voices"], capture_output=True, timeout=15, creationflags=_NO_WINDOW)
            lines = r.stdout.decode("utf-8", "replace").splitlines()[1:]
        except (OSError, subprocess.SubprocessError):
            return VoiceList([], "فهرست صداهای eSpeak خوانده نشد.")
        out = []
        for ln in lines:
            parts = ln.split()
            if len(parts) >= 4 and re.match(r"^[a-z]{2,3}", parts[1]):
                g = parts[2].split("/")[-1]
                out.append(Voice(parts[1], parts[3].replace("_", " "), parts[1], "male" if g == "M" else "female" if g == "F" else ""))
        return VoiceList(out)

    def synth(self, req: SynthRequest) -> Audio:
        exe = find_espeak()
        if not exe:
            raise EngineError("eSpeak NG نصب نیست.")
        voice = req.voice if re.match(r"^[A-Za-z0-9_\-+]{1,30}$", req.voice or "") else req.lang
        speed = max(80, min(400, round(175 * (1 + req.rate / 100))))
        fd, out = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:                                                    # -w (a real file) gives a correct WAV header; --stdout writes an "endless" one
            r = subprocess.run([exe, "-v", voice, "-s", str(speed), "-w", out, "--stdin"], input=req.text.encode("utf-8"),
                               capture_output=True, timeout=40, creationflags=_NO_WINDOW)
            data = Path(out).read_bytes() if os.path.isfile(out) else b""
        except subprocess.TimeoutExpired:
            raise EngineError("مهلت eSpeak تمام شد.") from None
        except OSError as exc:
            raise EngineError(f"اجرای eSpeak ممکن نشد ({type(exc).__name__}).") from None
        finally:
            try:
                os.unlink(out)
            except OSError:
                pass
        if r.returncode != 0 or data[:4] != b"RIFF" or len(data) < 100:
            raise EngineError("eSpeak صدایی تولید نکرد.")
        return Audio(data, ".wav")
