"""TransiaApp: wires settings, secrets, banks, engines, capture, OCR, runner, overlay and hotkeys.

All long work (OCR provider benchmark, engine check, translation, capture) runs off the GUI
thread; the GUI only reacts to Qt signals.
"""
from __future__ import annotations

import collections
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .capture.backends import CaptureManager, MonitorSource, MssBackend
from .capture.base import is_black
from .core.config import Settings
from .core.engine_factory import build_engine
from .core.hotkeys import HotkeyManager
from .core.profiles import ProfileManager
from .core.prompts import PromptStore
from .core.textfilter import build_filter
from .core.regions import RegionStore, region_from_client, region_from_pixels
from .core.runner import LiveRunner, RunnerEvents
from .core.secrets import SecretStore
from .core.service import TranslationService
from .core.speaker import SpeakerColors
from .core.tm import BankManager
from .core.updater import UpdateController
from .ocr.base import OcrResult
from .ocr.select import cache_entry, select_engine
from .ocr.rapid import available_providers
from .overlay.manager import OverlayManager
from .overlay.selector import RegionSelector
from .tts.studio import SpeechStudio
from . import __version__

ACTIONS = ("toggle_live", "select_region", "translate_once", "toggle_overlay", "pause", "open_settings")


class _OcrProxy:
    """Lets the runner exist before the OCR benchmark finished; reads fail loudly until then."""

    def __init__(self, app: "TransiaApp"):
        self.app = app

    def read(self, frame) -> OcrResult:
        eng = self.app.ocr_engine
        if eng is None:
            raise RuntimeError("OCR هنوز آماده نیست.")
        return eng.read(frame)


class TransiaApp(QObject):
    hotkey_action = Signal(str)
    status = Signal(str)                    # human-readable one-liners for the UI
    ocr_ready = Signal(str)                 # provider summary
    engine_checked = Signal(bool, str)
    live_changed = Signal(bool)
    regions_changed = Signal()
    hotkeys_applied = Signal(dict)
    profile_changed = Signal()              # the active game profile switched
    profiles_changed = Signal()             # profiles were created / deleted

    def __init__(self, data_dir: str | Path, *, capture=None, ocr_engine=None, hotkey_api_factory=None,
                 http=None, start_hotkeys: bool = True, monitors=None, parent=None):
        super().__init__(parent)
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.settings = Settings(self.dir / "settings.json")
        self.secrets = SecretStore(self.dir / "secrets.json")
        self.banks = BankManager(self.dir / "banks")
        self.prompts = PromptStore(self.dir / "prompts.json")
        self.regions = RegionStore(self.settings)
        self.profiles = ProfileManager(self.settings, self.banks, self.prompts, self.regions)
        self.regions.migrate()                              # regions from older versions -> the profile active now
        self.profiles.migrate()
        self._loading_profile = False
        self.speech = SpeechStudio(self.dir, self.settings, self.secrets, self.profiles, parent=self)   # idle until the user enables it
        self.updates = UpdateController(self.settings, __version__, parent=self)
        self._filter_cache: tuple = ((), lambda t: t)
        self.colors = SpeakerColors(self.settings.get("speakers.colors", {}), enabled=bool(self.settings.get("speakers.enabled", True)))
        self._http = http
        self._monitors = monitors or MonitorSource()
        self.capture = capture or CaptureManager(self.settings.get("capture.mode", "auto"), self.settings.get("capture.window_title", ""),
                                                 self.settings.get("capture.window_exe", ""), monitors=self._monitors)
        self.ocr_engine = ocr_engine
        self.ocr_summary = "" if ocr_engine is None else "تزریق‌شده"
        self._ocr_thread: threading.Thread | None = None
        self._engine = None
        self._engine_key = None
        self._context = collections.deque(maxlen=4)
        self.api_ok: bool | None = None
        self.api_message = ""
        self.live = False

        self.service = TranslationService(self.current_engine, self._game_bank(), [self.banks.open("")],
                                          src_lang=self.settings.get("general.src_lang", "en"),
                                          tgt_lang=self.settings.get("general.tgt_lang", "fa"),
                                          offline_only=bool(self.settings.get("general.offline_only", False)),
                                          min_letters=int(self.settings.get("ocr.min_letters", 3)))
        self.overlay = OverlayManager(self.settings, self.colors, self._monitors, self)
        self.runner = self._make_runner()
        self.speech.policy_changed.connect(lambda: self.overlay.clear_all() if self.speech.subtitles_suppressed() else None)
        self.selector = RegionSelector(self)
        self.selector.finished.connect(self._on_selected)
        self._pending_select = "region"
        self._edit_id = None
        self._seed_profile_capture()
        self.hotkeys = HotkeyManager(lambda a: self.hotkey_action.emit(a), hotkey_api_factory)
        self.hotkey_action.connect(self.handle_action)
        self._capture_timer = QTimer(self)
        self._capture_timer.setSingleShot(True)
        self._capture_timer.setInterval(150)
        self._capture_timer.timeout.connect(self._apply_capture_settings)
        self.settings.on_change(self._on_setting)
        if start_hotkeys:
            self.apply_hotkeys()

    # ---- engine / banks / prompt ------------------------------------------------------------------
    def current_engine(self):
        eid = self.settings.get("general.engine", "gemini")
        key = (eid, repr(self.settings.get(f"engines.{eid}")), self.secrets.get(eid))
        if key != self._engine_key:
            self._engine = build_engine(eid, self.settings, self.secrets, self._http)
            self._engine_key = key
        return self._engine

    def _game_bank(self):
        return self.banks.open(self.settings.get("general.game", ""))

    def _translate_kwargs(self) -> dict:
        eid, game = self.settings.get("general.engine", ""), self.settings.get("general.game", "")
        return {"style_prompt": self.prompts.resolve(eid, game).text, "game": game,
                "detect_separator": bool(self.settings.get("speakers.detect_separator", True)),
                "known_speakers": list((self.settings.get("speakers.colors", {}) or {}).keys()),
                "context_lines": list(self._context)}

    def _on_translation(self, rid, result, rect, source) -> None:
        for s in result.sentences:
            if s.translation and s.origin != "skipped":
                self._context.append(s.source)
        try:
            self.speech.on_translation(result)               # independent of the subtitle: never breaks translation
        except Exception:
            import logging
            logging.getLogger("transia.tts").exception("speech studio")
        if self.speech.subtitles_suppressed():               # 'read only' mode: the text goes to the speech studio, not on screen
            return
        self.overlay.show(rid, result, rect, source)

    def _make_runner(self) -> LiveRunner:
        ev = RunnerEvents(on_translation=self._on_translation, on_clear=self.overlay.clear,
                          on_status=lambda m: self.status.emit(m))
        return LiveRunner(capture=self.capture, ocr=_OcrProxy(self), service=self.service, regions=self.regions.enabled,
                          monitors=self._monitors, events=ev,
                          poll_s=int(self.settings.get("ocr.poll_ms", 120)) / 1000,
                          min_gap_s=int(self.settings.get("ocr.min_gap_ms", 150)) / 1000,
                          hold_s=int(self.settings.get("display.hold_ms", 700)) / 1000,
                          text_diff=int(self.settings.get("ocr.text_diff", 3)),
                          min_letters=int(self.settings.get("ocr.min_letters", 3)),
                          translate_kwargs=self._translate_kwargs, client_rect=lambda: self.capture.client_rect(),
                          text_filter=self._filter_text)

    # ---- profiles ------------------------------------------------------------------------------------------------
    def _filter_text(self, text: str) -> str:
        """Remove this profile's ignore-words from OCR text (compiled once per word list)."""
        key = (tuple(self.profiles.ignore_words()), *self.profiles.ignore_options())
        if key != self._filter_cache[0]:
            self._filter_cache = (key, build_filter(list(key[0]), key[1], key[2]))
        return self._filter_cache[1](text)

    def _seed_profile_capture(self) -> None:
        """First run with profiles: the game window chosen so far becomes the active profile's window."""
        d = self.profiles.data()
        if "window_title" not in d and (self.settings.get("capture.window_title") or self.settings.get("capture.window_exe")):
            self.profiles.set_data("window_title", self.settings.get("capture.window_title", ""))
            self.profiles.set_data("window_exe", self.settings.get("capture.window_exe", ""))

    def _load_profile_capture(self) -> None:
        d = self.profiles.data()
        self._loading_profile = True
        try:
            self.settings.set("capture.window_title", d.get("window_title", ""), save=False)
            self.settings.set("capture.window_exe", d.get("window_exe", ""), save=False)
        finally:
            self._loading_profile = False

    def create_profile(self, name: str, activate: bool = True) -> str:
        n = self.profiles.create(name)
        self.profiles_changed.emit()
        if activate:
            self.profiles.set_active(n)
        return n

    def delete_profile(self, name: str, delete_bank: bool = False) -> dict:
        info = self.profiles.delete(name, delete_bank)
        self.overlay.clear_all()
        self.profiles_changed.emit()
        self.regions_changed.emit()
        return info

    # ---- settings reactions --------------------------------------------------------------------------
    def _on_setting(self, key: str) -> None:
        if key == "general.game":
            self.service.set_memories(self._game_bank(), [self.banks.open("")])
            self._context.clear()
            self._load_profile_capture()                      # this game's window ...
            self.runner.clear_all()                           # ... and its regions replace the previous game's
            self.overlay.clear_all()
            self.speech.on_profile_changed()
            self.profile_changed.emit()
            self.regions_changed.emit()
        elif key == "general.offline_only":
            self.service.offline_only = bool(self.settings.get(key))
        elif key in ("general.src_lang", "general.tgt_lang"):
            self.service.src_lang = self.settings.get("general.src_lang", "en")
            self.service.tgt_lang = self.settings.get("general.tgt_lang", "fa")
        elif key == "ocr.poll_ms":
            self.runner.poll_s = int(self.settings.get(key)) / 1000
        elif key == "ocr.min_gap_ms":
            self.runner.min_gap_s = int(self.settings.get(key)) / 1000
        elif key == "display.hold_ms":
            self.runner.hold_s = int(self.settings.get(key)) / 1000
        elif key == "ocr.text_diff":
            self.runner.text_diff = int(self.settings.get(key))
        elif key.startswith("capture."):
            if not self._loading_profile and key in ("capture.window_title", "capture.window_exe"):
                self.profiles.set_data(key.split(".")[1], self.settings.get(key, ""))      # remembered for THIS profile
            self._capture_timer.start()                       # several capture.* keys change together: apply once
        elif key.endswith((".models", ".models_at")):
            pass                                                # a refreshed model list changes nothing about the connection
        elif key.startswith("general.engine") or key.startswith("engines."):
            self.api_ok, self.api_message = None, ""
            self.warm_engine()

    def _apply_capture_settings(self) -> None:
        self.capture.configure(self.settings.get("capture.mode", "auto"), self.settings.get("capture.window_title", ""),
                               self.settings.get("capture.window_exe", ""))
        self.runner.clear_all()                               # old geometry/surface: re-read everything

    # ---- OCR -------------------------------------------------------------------------------------------
    def start_ocr_selection(self) -> None:
        """Benchmark/choose the OCR provider in the background (first start takes a few seconds)."""
        if self.ocr_engine is not None or (self._ocr_thread and self._ocr_thread.is_alive()):
            return

        def work():
            try:
                have = available_providers()
                sel = select_engine(self.settings.get("ocr.provider", "auto"), self.settings.get("ocr.provider_cache", {}))
                if sel.engine is None:
                    self.ocr_summary = "OCR راه‌اندازی نشد: " + sel.summary()
                else:
                    self.ocr_engine = sel.engine
                    self.ocr_summary = f"{sel.engine.info()}  ({sel.summary()})"
                    if not sel.from_cache and self.settings.get("ocr.provider", "auto") == "auto":
                        self.settings.set("ocr.provider_cache", cache_entry(sel, have))
            except Exception as exc:
                self.ocr_summary = f"OCR راه‌اندازی نشد: {exc}"
            self.ocr_ready.emit(self.ocr_summary)
        self._ocr_thread = threading.Thread(target=work, name="transia-ocr-init", daemon=True)
        self._ocr_thread.start()

    def warm_engine(self) -> None:
        """Open the connection to the translation service in the background so the first subtitle is not slowed
        down by the TLS handshake."""
        def work():
            try:
                eng = self.current_engine()
                if eng is not None and not self.settings.get("general.offline_only", False):
                    eng.warm()
            except Exception:
                pass
        threading.Thread(target=work, name="transia-warm", daemon=True).start()

    # ---- engine check -----------------------------------------------------------------------------------
    def check_engine(self) -> None:
        def work():
            eng = self.current_engine()
            if eng is None:
                self.api_ok, self.api_message = False, "موتور انتخاب‌شده فعال/تنظیم نشده است."
            else:
                try:
                    out = eng.check()
                    self.api_ok, self.api_message = bool(out), (f"متصل ✓  نمونه: {out}" if out else "پاسخ خالی")
                except Exception as exc:
                    self.api_ok, self.api_message = False, str(exc)
            self.engine_checked.emit(bool(self.api_ok), self.api_message)
        threading.Thread(target=work, name="transia-engine-check", daemon=True).start()

    # ---- live control -----------------------------------------------------------------------------------------
    def start_live(self) -> bool:
        if self.ocr_engine is None:
            self.status.emit("OCR هنوز آماده نیست؛ چند ثانیه دیگر دوباره امتحان کنید.")
            self.start_ocr_selection()
            return False
        if not self.regions.enabled():
            self.status.emit("هیچ محدوده‌ی فعالی تعریف نشده است. ابتدا یک محدوده انتخاب کنید.")
            return False
        self.warm_engine()
        self.runner.resume()
        self.runner.start()
        self.live = True
        self.live_changed.emit(True)
        return True

    def stop_live(self) -> None:
        self.runner.stop()
        self.runner = self._make_runner()                 # a stopped runner cannot restart: build a fresh one
        self.overlay.clear_all()
        self.live = False
        self.live_changed.emit(False)

    def toggle_live(self) -> None:
        self.stop_live() if self.live else self.start_live()

    # ---- hotkeys -----------------------------------------------------------------------------------------------
    def apply_hotkeys(self) -> dict:
        st = self.hotkeys.set_bindings({a: self.settings.get(f"hotkeys.{a}", "") for a in ACTIONS})
        self.hotkeys_applied.emit(st)
        return st

    def handle_action(self, action: str) -> None:
        if action == "toggle_live":
            self.toggle_live()
        elif action == "select_region":
            self.begin_selection("region")
        elif action == "translate_once":
            self.begin_selection("once")
        elif action == "toggle_overlay":
            self.status.emit("ترجمه نمایش داده می‌شود" if self.overlay.toggle() else "ترجمه پنهان شد")
        elif action == "pause":
            if not self.live:
                return
            self.runner.resume() if self.runner.paused else self.runner.pause()
            self.status.emit("متوقف شد" if self.runner.paused else "ادامه یافت")
        elif action == "open_settings":
            self.status.emit("open_settings")

    # ---- selection -----------------------------------------------------------------------------------------------
    def _screenshots(self) -> dict:
        shots = {}
        try:
            be = MssBackend(self._monitors)
            for m in self._monitors():
                f = be.grab((m.left, m.top, m.width, m.height))
                shots[m.index] = None if f is None or is_black(f) else f
        except Exception as exc:
            self.status.emit(f"گرفتن تصویر برای انتخاب محدوده ممکن نشد: {exc}")
        return shots

    def begin_selection(self, mode: str = "region", initial=None, region_id: str | None = None) -> None:
        """mode: 'region' (new persistent), 'once' (one-shot), 'edit' (replace the geometry of ``region_id``)."""
        if self.selector.active:
            return
        self._pending_select = mode
        self._edit_id = region_id
        mons = self._monitors()
        existing = []
        client = self.capture.client_rect()
        from .core.regions import resolve
        for r in self.regions.all():
            rr = resolve(r, mons, client)
            if rr:
                existing.append(rr)
        auto = mode == "once" and bool(self.settings.get("general.once_auto_confirm", True))
        hint = "ناحیه را بکشید؛ با رها کردن ماوس ترجمه می‌شود  •  Esc = لغو" if auto else None
        self.selector.start(mons, self._screenshots(), existing, initial, auto, hint)

    def _on_selected(self, rect) -> None:
        if rect is None:
            return
        if self._pending_select == "once":
            if self.ocr_engine is None:
                self.status.emit("OCR هنوز آماده نیست.")
                return
            threading.Thread(target=lambda: self.runner.translate_once(rect), name="transia-once", daemon=True).start()
            return
        n = len(self.regions.all()) + 1
        reg = self._region_from_rect(rect, f"محدوده {n}")
        if self._pending_select == "edit" and self._edit_id:
            old = next((r for r in self.regions.all() if r.id == self._edit_id), None)
            if old is not None:
                reg.id, reg.name, reg.enabled = old.id, old.name, old.enabled
                self.regions.update(reg)
                self.runner.invalidate_region(reg.id)
                self.regions_changed.emit()
                self.status.emit(f"«{reg.name}» به‌روز شد")
                return
        self.regions.add(reg)
        self.regions_changed.emit()
        self.status.emit(f"«{reg.name}» ذخیره شد")

    def _region_from_rect(self, rect, name):
        client = self.capture.client_rect()
        if client is not None and self.settings.get("capture.mode", "auto") != "screen" and \
                client[0] <= rect[0] < client[0] + client[2] and client[1] <= rect[1] < client[1] + client[3]:
            return region_from_client(rect, client, name)
        return region_from_pixels(rect, self._monitors(), name)

    # ---- shutdown ----------------------------------------------------------------------------------------------------
    def shutdown(self) -> None:
        try:
            self.speech.shutdown()
            self.runner.stop()
        finally:
            self.hotkeys.stop()
            self.capture.close()
            self.overlay.clear_all()
            self.banks.close_all()
