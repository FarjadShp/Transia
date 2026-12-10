"""Client of the Piper worker process: one persistent process, started on first use, kept while the studio is enabled."""
from __future__ import annotations

import itertools
import json
import os
import queue
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from .base import Cancelled, EngineError
from .piper_worker_src import WORKER_SOURCE

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_ids = itertools.count(1)


class PiperProcess:
    def __init__(self, python_exe, worker_path, cwd=None, env_extra: dict | None = None, ready_timeout: float = 60.0):
        self.python_exe, self.worker_path = str(python_exe), Path(worker_path)
        self.cwd = str(cwd) if cwd else None
        self.env_extra, self.ready_timeout = env_extra or {}, ready_timeout
        self._proc: subprocess.Popen | None = None
        self._waiters: dict[int, queue.Queue] = {}
        self._events: queue.Queue = queue.Queue()
        self._err: deque[str] = deque(maxlen=20)
        self._lock = threading.RLock()          # serialises start/stop and the single request channel
        self.starts = 0

    # ---- lifecycle -----------------------------------------------------------------------------------------------------------------------
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self.alive() else None

    def start(self) -> None:
        with self._lock:
            if self.alive():
                return
            self._cleanup()
            self.worker_path.parent.mkdir(parents=True, exist_ok=True)
            if not self.worker_path.is_file() or self.worker_path.read_text(encoding="utf-8") != WORKER_SOURCE:
                self.worker_path.write_text(WORKER_SOURCE, encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
            env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", **self.env_extra})
            try:
                self._proc = subprocess.Popen([self.python_exe, str(self.worker_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                              stderr=subprocess.PIPE, cwd=self.cwd, env=env, creationflags=_NO_WINDOW)
            except OSError as exc:
                self._proc = None
                raise EngineError(f"اجرای Piper ممکن نشد ({type(exc).__name__}). از بخش مدل‌های آفلاین «بررسی نصب» یا «نصب مجدد» را بزنید.") from None
            self.starts += 1
            self._events = queue.Queue()
            threading.Thread(target=self._read_out, args=(self._proc, self._events), name="piper-out", daemon=True).start()
            threading.Thread(target=self._read_err, args=(self._proc,), name="piper-err", daemon=True).start()
            try:
                ev = self._events.get(timeout=self.ready_timeout)
            except queue.Empty:
                self.stop()
                raise EngineError("Piper در زمان مقرر آماده نشد.") from None
            if ev.get("event") != "ready":
                err = ev.get("error") or self._stderr_tail() or "نامشخص"
                self.stop()
                raise EngineError(f"Piper شروع نشد: {err[:300]}")

    def stop(self) -> None:
        """Ask the worker to quit, then make sure it is gone and every pipe is closed."""
        with self._lock:
            p, self._proc = self._proc, None
            if p is None:
                return
            try:
                if p.poll() is None and p.stdin:
                    p.stdin.write(b'{"cmd": "quit"}\n')
                    p.stdin.flush()
                    p.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired, ValueError):
                pass
            if p.poll() is None:
                p.kill()
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
            for pipe in (p.stdin, p.stdout, p.stderr):
                try:
                    if pipe:
                        pipe.close()
                except OSError:
                    pass
            self._fail_waiters("Piper متوقف شد.")

    def _cleanup(self) -> None:
        self._waiters.clear()
        self._err.clear()

    # ---- reader threads ----------------------------------------------------------------------------------------------------------------
    def _read_out(self, proc, events) -> None:
        try:
            for raw in proc.stdout:
                try:
                    msg = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if "event" in msg:
                    events.put(msg)
                else:
                    w = self._waiters.get(msg.get("id"))
                    if w is not None:
                        w.put(msg)
        except (OSError, ValueError):
            pass
        events.put({"event": "fatal", "error": self._stderr_tail() or "Piper بسته شد."})
        if self._proc is proc or self._proc is None:                # a stale reader of an older process must not fail new requests
            self._fail_waiters(self._stderr_tail() or "فرایند Piper به‌طور غیرمنتظره بسته شد.")

    def _read_err(self, proc) -> None:
        try:
            for raw in proc.stderr:
                self._err.append(raw.decode("utf-8", "replace").rstrip())
        except (OSError, ValueError):
            pass

    def _stderr_tail(self) -> str:
        return " | ".join(list(self._err)[-3:])[:300]

    def _fail_waiters(self, why: str) -> None:
        for w in list(self._waiters.values()):
            w.put({"ok": False, "error": why, "dead": True})

    # ---- requests ----------------------------------------------------------------------------------------------------------------------------
    def synth(self, model: str, config: str, text: str, length_scale: float, out: str, *, timeout: float = 90.0, cancelled=lambda: False) -> None:
        """Blocking; the WAV is written to ``out``. A crashed worker is restarted once, transparently."""
        for attempt in (1, 2):
            self.start()
            rid = next(_ids)
            box: queue.Queue = queue.Queue()
            self._waiters[rid] = box
            try:
                with self._lock:
                    proc = self._proc
                    if proc is None or proc.poll() is not None:
                        raise _Dead()
                    try:
                        proc.stdin.write((json.dumps({"id": rid, "cmd": "synth", "model": model, "config": config, "text": text,
                                                      "length_scale": length_scale, "out": out}, ensure_ascii=False) + "\n").encode("utf-8"))
                        proc.stdin.flush()
                    except (OSError, ValueError):
                        raise _Dead() from None
                end = time.monotonic() + timeout
                while True:
                    try:
                        msg = box.get(timeout=0.1)
                        break
                    except queue.Empty:
                        if cancelled():
                            raise Cancelled("cancelled")
                        if time.monotonic() > end:
                            self.stop()                                          # hung: free it, next call starts a fresh one
                            raise EngineError("Piper در زمان مقرر پاسخ نداد و متوقف شد.") from None
                if msg.get("dead"):
                    raise _Dead(msg.get("error", ""))
                if not msg.get("ok"):
                    raise EngineError(f"Piper نتوانست متن را بخواند: {str(msg.get('error', ''))[:200]}")
                return
            except _Dead as d:
                self.stop()
                if attempt == 2:
                    raise EngineError(f"Piper بسته شد و راه‌اندازی دوباره هم کمک نکرد: {d.args[0] if d.args else self._stderr_tail()}"[:300]) from None
            finally:
                self._waiters.pop(rid, None)


class _Dead(Exception):
    pass
