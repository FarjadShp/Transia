"""Home, Engines and Regions pages."""
from __future__ import annotations

import json
import threading
import time

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QHeaderView, QAbstractItemView,
                               QInputDialog, QSpinBox)

from ..core.engine_factory import ENGINE_LABELS, UNOFFICIAL, build_engine
from ..engines import ENGINES
from ..core.profiles import ProfileError
from ..i18n import tr, trf
from ..core.regions import resolve
from .kit import Card, Page, button_grid, label, selected_row, set_state, side_button, wide_field

LANGS = [("English — انگلیسی", "en"), ("日本語 — ژاپنی", "ja"), ("한국어 — کره‌ای", "ko"), ("中文 — چینی", "zh"),
         ("Русский — روسی", "ru"), ("Deutsch — آلمانی", "de"), ("Français — فرانسوی", "fr"), ("Español — اسپانیایی", "es"),
         ("Italiano — ایتالیایی", "it"), ("Português — پرتغالی", "pt"), ("Türkçe — ترکی", "tr"), ("العربية — عربی", "ar"),
         ("فارسی", "fa")]
AUTO_LANG = ("تشخیص خودکار زبان مبدأ", "auto")      # offered only by engines that detect the source language themselves


class HomePage(Page):
    def __init__(self, app):
        super().__init__("صفحه اصلی", "وضعیت ترجمه و ابزارهای سریع")
        self.app = app
        pc = Card("پروفایل بازی", "با تغییر پروفایل، بانک ترجمه، محدوده‌ها و پنجره‌ی بازی هم عوض می‌شود.")
        self.profile = QComboBox()
        self.profile.activated.connect(self._pick_profile)
        new_p = QPushButton("پروفایل جدید…")
        new_p.clicked.connect(self._new_profile)
        pc.row("بازی فعال", self.profile, new_p)
        self.profile_info = label("", "muted", True)
        pc.add(self.profile_info)
        self.body.addWidget(pc)
        app.profile_changed.connect(self._sync_profiles)
        app.profiles_changed.connect(self._sync_profiles)
        app.regions_changed.connect(self._sync_profiles)

        c = Card("ترجمه زنده")
        self.state = label("", "h1")
        self.btn = QPushButton("شروع ترجمه زنده")
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(app.toggle_live)
        top = QHBoxLayout()
        top.addWidget(self.state, 1)
        top.addWidget(self.btn)
        c.add(top)
        self.msg = label("", "muted", True)
        c.add(self.msg)
        self.body.addWidget(c)

        s = Card("وضعیت سیستم")
        self.vals: dict[str, QLabel] = {}
        for key, title in (("engine", "موتور فعال"), ("api", "اتصال API"), ("ocr", "OCR"), ("capture", "روش capture"),
                           ("game", "بازی / بانک ترجمه"), ("tm", "ترجمه‌های ذخیره‌شده"), ("lat", "تأخیر آخرین ترجمه"), ("regions", "محدوده‌های فعال")):
            v = label("—")
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v.setWordWrap(True)
            self.vals[key] = v
            s.row(title, v)
        self.body.addWidget(s)

        q = Card("ابزارهای سریع")
        btns = []
        for text, fn in (("انتخاب محدوده‌ی جدید", lambda: app.begin_selection("region")),
                         ("ترجمه‌ی یک‌باره", lambda: app.begin_selection("once")),
                         ("نمایش / پنهان‌کردن ترجمه", lambda: app.handle_action("toggle_overlay")),
                         ("توقف / ادامه", lambda: app.handle_action("pause")),
                         ("آزمایش اتصال موتور", app.check_engine)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, f=fn: f())
            btns.append(b)
        q.add(button_grid(btns, 3))
        q.add(label("برای بهترین نتیجه بازی را در حالت Borderless / Windowed اجرا کنید؛ در Fullscreen انحصاری ویندوز اجازه‌ی نمایش روی بازی را نمی‌دهد.", "muted", True))
        self.body.addWidget(q)

        self.log: list[str] = []
        app.status.connect(self._on_status)
        app.live_changed.connect(lambda _: self.refresh())
        app.ocr_ready.connect(lambda _: self.refresh())
        app.engine_checked.connect(lambda ok, m: self.refresh())
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(700)
        self._sync_profiles()
        self.refresh()

    # ---- profile quick switch ---------------------------------------------------------------------------------
    def _sync_profiles(self) -> None:
        pm = self.app.profiles
        self.profile.blockSignals(True)
        self.profile.clear()
        for name in [""] + pm.names():
            self.profile.addItem(pm.label(name), name)
        self.profile.setCurrentIndex(max(0, self.profile.findData(pm.active())))
        self.profile.blockSignals(False)
        self._update_profile_info()

    def _update_profile_info(self) -> None:
        n = len(self.app.regions.all())
        self.profile_info.setText(f"{n} محدوده برای این پروفایل   •   {self.app.service.write_tm.count():,} جمله در بانک")

    def _pick_profile(self) -> None:
        try:
            self.app.profiles.set_active(self.profile.currentData())
        except ProfileError as exc:
            self.app.status.emit(str(exc))

    def _new_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "پروفایل جدید", "نام بازی:")
        if ok and name.strip():
            try:
                self.app.create_profile(name, activate=True)
            except ProfileError as exc:
                self.app.status.emit(str(exc))

    def _on_status(self, msg: str) -> None:
        if msg == "open_settings":
            return
        self.log.append(msg)
        del self.log[:-4]
        self.msg.setText("  •  ".join(reversed(self.log)))

    def refresh(self) -> None:
        a, st = self.app, self.app.settings
        live = a.live
        paused = live and a.runner.paused
        self.state.setText("در حال ترجمه" if live and not paused else "متوقف‌شده (Pause)" if paused else "غیرفعال")
        self.btn.setText("توقف ترجمه" if live else "شروع ترجمه زنده")
        eid = st.get("general.engine", "")
        self.vals["engine"].setText(ENGINE_LABELS.get(eid, eid) + ("  —  حالت فقط‌آفلاین" if st.get("general.offline_only") else ""))
        ok = a.api_ok
        eng = a.current_engine()
        health = eng.health() if eng is not None else ""
        self.vals["api"].setText(("آزمایش نشده" if ok is None else a.api_message) + (f"\n{health}" if health else ""))
        set_state(self.vals["api"], "" if ok is None else "ok" if ok else "err")
        self.vals["ocr"].setText(a.ocr_summary or "در حال آماده‌سازی…")
        notes = getattr(a.capture, "notes", None)
        self.vals["capture"].setText((getattr(a.capture, "active", "") or "—") + (f"   ({notes[-1]})" if notes else ""))
        game = st.get("general.game", "") or "عمومی"
        self.vals["game"].setText(game)
        self.vals["tm"].setText(trf("{n} جمله   •   از بانک: {h}   •   درخواست موتور: {e}", n=f"{a.service.write_tm.count():,}",
                                    h=f"{a.service.stats['tm_hits']:,}", e=f"{a.service.stats['engine_sentences']:,}"))
        t = a.runner.last_timing
        self.vals["lat"].setText("—" if not t else
                                 trf("مجموع {total} ms   =   تشخیص تغییر {d}  +  OCR {o}  +  ترجمه {t}", total=f"{t['total_ms']:.0f}", d=f"{t['detect_ms']:.0f}",
                                     o=f"{t['ocr_ms']:.0f}", t=f"{t['translate_ms']:.0f}")
                                 + (tr("   (از بانک، بدون اینترنت)") if t["from_bank"] else trf("   (پاسخ موتور {ms} ms)", ms=f"{t['engine_ms']:.0f}")))
        self._update_profile_info()
        regs = a.regions.all()
        self.vals["regions"].setText(trf("{a} از {b}", a=len(a.regions.enabled()), b=len(regs)))

    def on_show(self) -> None:
        self.refresh()


class EnginesPage(Page):
    models_ready = Signal(str, object, str)                    # engine id, models or None, error text

    def __init__(self, app):
        super().__init__("موتورهای ترجمه", "موتور فعال، کلیدهای API و تنظیمات اتصال")
        self.app, st = app, app.settings
        self._models: dict[str, tuple] = {}
        self.models_ready.connect(self._models_done)
        c = Card("انتخاب موتور")
        self.combo = QComboBox()
        for eid, lab in ENGINE_LABELS.items():
            self.combo.addItem(lab, eid)
        self.combo.setCurrentIndex(max(0, self.combo.findData(st.get("general.engine", "gemini"))))
        self.combo.currentIndexChanged.connect(self._engine_changed)
        c.row("موتور فعال", self.combo)
        self.kind = label("", "muted", True)             # official / unofficial connection + limits of the chosen engine
        c.add(self.kind)
        self.src, self.tgt = QComboBox(), QComboBox()
        self.src.addItem(*AUTO_LANG)
        for lab, code in LANGS:
            self.src.addItem(lab, code)
            self.tgt.addItem(lab, code)
        self.src.setCurrentIndex(max(0, self.src.findData(st.get("general.src_lang", "en"))))
        self.tgt.setCurrentIndex(max(0, self.tgt.findData(st.get("general.tgt_lang", "fa"))))
        self.src.currentIndexChanged.connect(lambda: st.set("general.src_lang", self.src.currentData()))
        self.tgt.currentIndexChanged.connect(lambda: st.set("general.tgt_lang", self.tgt.currentData()))
        c.row("زبان مبدأ", self.src)
        c.row("زبان مقصد", self.tgt)
        self.offline = QCheckBox("فقط از بانک ترجمه استفاده شود (بدون اتصال به اینترنت)")
        self.offline.setChecked(bool(st.get("general.offline_only", False)))
        self.offline.toggled.connect(lambda v: st.set("general.offline_only", bool(v)))
        c.add(self.offline)
        self.body.addWidget(c)

        self.stack = QStackedWidget()
        self.pages: dict[str, QWidget] = {}
        for eid in ENGINE_LABELS:
            w = getattr(self, f"_build_{eid}")()
            self.pages[eid] = w
            self.stack.addWidget(w)
        self.body.addWidget(self.stack)

        t = Card("آزمایش اتصال")
        h = QHBoxLayout()
        self.test_btn = QPushButton("آزمایش اتصال")
        self.test_btn.clicked.connect(self._test)
        self.result = label("", "muted", True)
        h.addWidget(self.test_btn)
        h.addWidget(self.result, 1)
        t.add(h)
        self.secure = label("", "muted", True)
        t.add(self.secure)
        self.body.addWidget(t)
        app.engine_checked.connect(self._checked)
        self._engine_changed()

    # ---- helpers ----------------------------------------------------------------------------
    def _key_field(self, secret_name: str) -> QLineEdit:
        e = QLineEdit()
        e.setEchoMode(QLineEdit.EchoMode.Password)
        e.setPlaceholderText("ذخیره شده — برای تغییر، کلید جدید را وارد کنید" if self.app.secrets.get(secret_name) else "کلید API")
        e.editingFinished.connect(lambda: self._save_key(secret_name, e))
        return e

    def _save_key(self, name: str, e: QLineEdit) -> None:
        v = e.text().strip()
        if v:
            self.app.secrets.set(name, v)
            e.clear()
            e.setPlaceholderText("ذخیره شد ✓ — برای تغییر، کلید جدید را وارد کنید")
            self.app.api_ok = None            # (the engine instance is rebuilt automatically: the key is part of its cache key)

    def _text(self, key: str, default: str = "", placeholder: str = "") -> QLineEdit:
        e = QLineEdit(str(self.app.settings.get(key, default) or ""))
        e.setPlaceholderText(placeholder)
        e.editingFinished.connect(lambda: self.app.settings.set(key, e.text().strip()))
        return e

    def _model_picker(self, card: Card, eid: str, defaults: list[str]) -> QComboBox:
        """Editable model box + a button that downloads the CURRENT list of models from the service."""
        st = self.app.settings
        combo = QComboBox()
        combo.setEditable(True)
        combo.addItems(list(st.get(f"engines.{eid}.models", []) or defaults))         # last downloaded list (works offline too)
        combo.setCurrentText(st.get(f"engines.{eid}.model", "") or "")
        combo.lineEdit().setPlaceholderText("نام مدل را بنویسید یا از فهرست انتخاب کنید")

        def save():
            st.set(f"engines.{eid}.model", combo.currentText().strip())
        combo.lineEdit().editingFinished.connect(save)
        combo.activated.connect(lambda _: save())
        btn = QPushButton("⟳ دریافت مدل‌ها")
        btn.setToolTip("فهرست مدل‌های فعلی را از سرور می‌گیرد تا مدل‌های تازه هم در دسترس باشند")
        btn.clicked.connect(lambda: self._fetch_models(eid))
        card.row("مدل", wide_field(combo), side_button(btn), stretch_last=False)
        status = label("", "muted", True)
        at = st.get(f"engines.{eid}.models_at")
        if st.get(f"engines.{eid}.models") and at:
            status.setText(f"{len(st.get(f'engines.{eid}.models')):,} مدل (آخرین دریافت: {time.strftime('%Y-%m-%d %H:%M', time.localtime(at))})")
        card.add(status)
        self._models[eid] = (combo, btn, status)
        return combo

    def _fetch_models(self, eid: str) -> None:
        combo, btn, status = self._models[eid]
        for field in {"gemini": ("gm_key",), "openai": ("oa_key", "oa_base"), "local_ai": ("la_key", "la_url")}.get(eid, ()):
            w = getattr(self, field, None)
            if w is not None:
                w.editingFinished.emit()                         # use what is typed right now (key / address)
        eng = build_engine(eid, self.app.settings, self.app.secrets, self.app._http)
        if eng is None:
            status.setText("موتور آماده نیست.")
            return
        btn.setEnabled(False)
        btn.setText("در حال دریافت…")
        set_state(status, "")
        status.setText("در حال گرفتن فهرست مدل‌ها از سرور…")

        def work():
            try:
                self.models_ready.emit(eid, eng.list_models(), "")
            except Exception as exc:
                self.models_ready.emit(eid, None, str(exc))
        threading.Thread(target=work, name="transia-models", daemon=True).start()

    def _models_done(self, eid: str, models, err: str) -> None:
        combo, btn, status = self._models[eid]
        btn.setEnabled(True)
        btn.setText("⟳ دریافت مدل‌ها")
        if models is None:
            set_state(status, "err")
            status.setText(f"دریافت فهرست ناموفق بود: {err}")
            return
        keep = combo.currentText()
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(models)
        combo.setCurrentText(keep)
        combo.blockSignals(False)
        self.app.settings.set(f"engines.{eid}.models", list(models), save=False)
        self.app.settings.set(f"engines.{eid}.models_at", time.time())
        note = "" if not keep or keep in models else "   — مدل فعلی شما در فهرست نیست؛ ممکن است قدیمی یا اشتباه نوشته شده باشد."
        set_state(status, "ok" if not note else "warn")
        status.setText(f"{len(models):,} مدل دریافت شد ✓{note}")

    def _json(self, key: str) -> QLineEdit:
        st = self.app.settings
        e = QLineEdit(json.dumps(st.get(key, {}) or {}, ensure_ascii=False))
        e.setPlaceholderText('{"temperature": 0.3}')

        def done():
            try:
                v = json.loads(e.text() or "{}")
                if not isinstance(v, dict):
                    raise ValueError
                set_state(e, "")
                e.setToolTip("")
                st.set(key, v)
            except ValueError:
                set_state(e, "err")
                e.setToolTip("باید یک شیء JSON معتبر باشد، مثل {\"temperature\": 0.3}")
        e.editingFinished.connect(done)
        return e

    def _build_google_cloud(self) -> QWidget:
        c = Card("Google Translate — API رسمی (Cloud Translation)", "پایدارترین روش. کلید را از Google Cloud Console بگیرید.")
        self.gc_key = self._key_field("google_cloud")
        c.row("کلید API", self.gc_key)
        return c

    def _web_card(self, eid: str, title: str, note: str) -> QWidget:
        """Shared card for the keyless web engines (Google Chrome-endpoint, Yandex)."""
        st = self.app.settings
        c = Card(title)
        c.add(label(note, "warn", True))
        chk = QCheckBox("خطرش را می‌پذیرم؛ فعال شود")
        chk.setChecked(bool(st.get(f"engines.{eid}.enabled", False)))
        chk.toggled.connect(lambda v: st.set(f"engines.{eid}.enabled", bool(v)))
        c.add(chk)
        setattr(self, f"enable_{eid}", chk)
        conc = QSpinBox()
        conc.setRange(1, 4)
        conc.setValue(int(st.get(f"engines.{eid}.max_concurrent", 2)))
        conc.valueChanged.connect(lambda v: st.set(f"engines.{eid}.max_concurrent", int(v)))
        gap = QSpinBox()
        gap.setRange(0, 2000)
        gap.setSuffix(" ms")
        gap.setValue(int(st.get(f"engines.{eid}.min_interval_ms", 60)))
        gap.valueChanged.connect(lambda v: st.set(f"engines.{eid}.min_interval_ms", int(v)))
        setattr(self, f"conc_{eid}", conc)
        setattr(self, f"gap_{eid}", gap)
        c.row("حداکثر درخواست هم‌زمان", conc)
        c.row("حداقل فاصله‌ی درخواست‌ها", gap)
        c.add(label("برای جلوگیری از خطای ۴۲۹ (محدودیت نرخ): درخواست‌ها محدود و منظم ارسال می‌شوند، جمله‌های یک دیالوگ در یک درخواست می‌روند، "
                    "و اگر یک مسیر مسدود شود خودکار مسیر بعدی و پس از چند ثانیه دوباره مسیر اصلی امتحان می‌شود. اگر باز هم ۴۲۹ دیدید، عدد «هم‌زمان» را ۱ و فاصله را ۲۰۰ بگذارید.", "muted", True))
        health = label("", "muted", True)
        c.add(health)
        setattr(self, f"_health_{eid}", health)
        return c

    def _build_google_free(self) -> QWidget:
        return self._web_card("google_free", "Google Translate — بدون کلید",
                              "ترجمه‌ی سریع بدون نیاز به کلید API، از طریق سرویس عمومی ترجمه‌ی گوگل. در صورت محدودیت یا قطعی یک مسیر، "
                              "به‌طور خودکار از مسیر جایگزین استفاده می‌شود. این سرویس API رسمی گوگل نیست و ممکن است تغییر کند.")

    def _build_yandex_free(self) -> QWidget:
        return self._web_card("yandex_free", "Yandex Translate — بدون کلید",
                              "ترجمه بدون نیاز به کلید API، از طریق سرویس عمومی ترجمه‌ی Yandex. این سرویس API رسمی نیست و ممکن است تغییر کند.")

    def _build_deepl_free(self) -> QWidget:
        return self._web_card("deepl_free", "DeepL — بدون کلید (غیررسمی)",
                              "ترجمه بدون کلید API و بدون ثبت‌نام، از طریق همان مسیر وبی که خود DeepL استفاده می‌کند. این مسیر API رسمی نیست؛ ممکن است هر زمان تغییر کند، "
                              "با خطای ۴۲۹ محدود شود یا بسته شود و استفاده از آن ممکن است با شرایط استفاده‌ی DeepL مغایر باشد. پایدار و رایگان‌بودن آن تضمین نمی‌شود. "
                              "پشتیبانی فارسی روی این مسیر باید در عمل آزمایش شود (دکمه‌ی «آزمایش اتصال»)؛ اگر نپذیرفت، از Google، Microsoft یا کلید رسمی DeepL استفاده کنید.")

    def _build_microsoft_free(self) -> QWidget:
        return self._web_card("microsoft_free", "Microsoft Translator — بدون کلید (غیررسمی)",
                              "ترجمه بدون کلید API و بدون ثبت‌نام، از طریق سرویس ترجمه‌ی مرورگر Edge (یک توکن کوتاه‌مدت خودکار گرفته می‌شود). "
                              "این مسیر API رسمی نیست؛ ممکن است تغییر کند یا محدود شود و سهمیه‌ی تضمین‌شده ندارد. زبان فارسی (fa) به‌عنوان مبدأ و مقصد پشتیبانی می‌شود.")

    def _build_deepl_api(self) -> QWidget:
        c = Card("DeepL — API رسمی", "پایدارترین روش. کلید را از حساب DeepL بگیرید (طرح رایگان هم وجود دارد؛ کلیدهای رایگان با «:fx» تمام می‌شوند).")
        self.dl_key = self._key_field("deepl_api")
        c.row("کلید API", self.dl_key)
        c.add(label("اگر DeepL جفت‌زبان انتخاب‌شده (مثلاً فارسی) را برای حساب شما نپذیرد، پیام خطای روشن نمایش داده می‌شود.", "muted", True))
        return c

    def _build_microsoft_api(self) -> QWidget:
        c = Card("Microsoft Translator — API رسمی (Azure)", "پایدارترین روش. یک منبع Translator در Azure بسازید و کلید آن را وارد کنید (طرح رایگان F0 وجود دارد).")
        self.ms_key = self._key_field("microsoft_api")
        c.row("کلید API", self.ms_key)
        self.ms_region = self._text("engines.microsoft_api.region", "", "مثلاً westeurope (برای منبع‌های منطقه‌ای لازم است)")
        c.row("منطقه (Region)", self.ms_region)
        self.ms_endpoint = self._text("engines.microsoft_api.endpoint", "", "اختیاری — خالی = آدرس پیش‌فرض Microsoft")
        c.row("آدرس سفارشی", self.ms_endpoint)
        return c

    def show_health(self) -> None:
        for eid in ("google_free", "yandex_free", "deepl_free", "microsoft_free"):
            lab = getattr(self, f"_health_{eid}", None)
            eng = self.app.current_engine() if self.app.settings.get("general.engine") == eid else None
            if lab is not None:
                lab.setText(("وضعیت مسیرها:  " + eng.health()) if eng is not None and eng.health() else "")

    def _build_gemini(self) -> QWidget:
        c = Card("Gemini AI — API رسمی")
        self.gm_key = self._key_field("gemini")
        c.row("کلید API", self.gm_key)
        self.gm_model = self._model_picker(c, "gemini", ["gemini-flash-latest", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash"])
        self.gm_think = QComboBox()
        for lab, v in (("خودکار (برای مدل‌های جدید: low = سریع)", "auto"), ("ارسال نشود", "off"), ("minimal", "minimal"),
                       ("low", "low"), ("medium", "medium"), ("high", "high")):
            self.gm_think.addItem(lab, v)
        self.gm_think.setCurrentIndex(max(0, self.gm_think.findData(self.app.settings.get("engines.gemini.thinking", "auto"))))
        self.gm_think.currentIndexChanged.connect(lambda: self.app.settings.set("engines.gemini.thinking", self.gm_think.currentData()))
        c.row("سطح thinking", self.gm_think)
        from .kit import LabeledSlider
        self.gm_send_temp = QCheckBox("ارسال Temperature (مدل‌های جدید Gemini 3.x آن را نادیده می‌گیرند)")
        self.gm_send_temp.setChecked(bool(self.app.settings.get("engines.gemini.send_temperature", False)))
        self.gm_send_temp.toggled.connect(lambda v: self.app.settings.set("engines.gemini.send_temperature", bool(v)))
        c.add(self.gm_send_temp)
        self.gm_temp = LabeledSlider(0, 1.5, 0.05, float(self.app.settings.get("engines.gemini.temperature", 0.3)), "{:.2f}")
        self.gm_temp.changed.connect(lambda v: self.app.settings.set("engines.gemini.temperature", v))
        c.row("Temperature", self.gm_temp)
        self.gm_params = self._json("engines.gemini.params")
        c.row("تنظیمات اضافه generationConfig (JSON)", self.gm_params)
        c.add(label("نام مدل را می‌توانید دستی هم بنویسید. برای ترجمه‌ی زنده سرعت مهم است، پس سطح thinking روی «low» است. اگر API خطا دهد، فیلد مشکل‌دار خودکار حذف و دوباره تلاش می‌شود. پرامپت اختصاصی در بخش «هوش مصنوعی و پرامپت» است.", "muted", True))
        return c

    def _build_openai(self) -> QWidget:
        c = Card("OpenAI API")
        self.oa_key = self._key_field("openai")
        c.row("کلید API", self.oa_key)
        self.oa_model = self._model_picker(c, "openai", [])
        self.oa_base = self._text("engines.openai.base_url", "https://api.openai.com/v1")
        c.row("آدرس پایه", self.oa_base)
        self.oa_params = self._json("engines.openai.params")
        c.row("پارامترهای اضافه (JSON)", self.oa_params)
        c.add(label("پارامترها بدون تغییر به درخواست اضافه می‌شوند (مثلاً max_completion_tokens). به‌صورت پیش‌فرض هیچ temperature ارسال نمی‌شود چون بعضی مدل‌ها آن را نمی‌پذیرند.", "muted", True))
        return c

    def _build_local_ai(self) -> QWidget:
        c = Card("هوش مصنوعی محلی (Ollama / LM Studio / سازگار با OpenAI)", "بدون نیاز به اینترنت.")
        self.la_url = self._text("engines.local_ai.base_url", "http://localhost:11434/v1")
        c.row("آدرس سرور", self.la_url)
        h = QHBoxLayout()
        for name, url in (("Ollama", "http://localhost:11434/v1"), ("LM Studio", "http://localhost:1234/v1")):
            b = QPushButton(name)
            b.clicked.connect(lambda _=False, u=url: (self.la_url.setText(u), self.app.settings.set("engines.local_ai.base_url", u)))
            h.addWidget(b)
        h.addStretch(1)
        c.add(h)
        self.la_model = self._model_picker(c, "local_ai", [])
        self.la_key = self._key_field("local_ai")
        c.row("کلید (اختیاری)", self.la_key)
        self.la_json = QCheckBox("درخواست خروجی JSON (اگر سرور خطا داد خودکار بدون آن تلاش می‌شود)")
        self.la_json.setChecked(bool(self.app.settings.get("engines.local_ai.json_mode", True)))
        self.la_json.toggled.connect(lambda v: self.app.settings.set("engines.local_ai.json_mode", bool(v)))
        c.add(self.la_json)
        self.la_params = self._json("engines.local_ai.params")
        c.row("پارامترهای اضافه (JSON)", self.la_params)
        return c

    # ---- actions ------------------------------------------------------------------------------------
    def _engine_changed(self) -> None:
        eid = self.combo.currentData()
        self.app.settings.set("general.engine", eid)
        self.stack.setCurrentWidget(self.pages[eid])
        self._sync_kind(eid)
        self.secure.setText("کلیدها با DPAPI ویندوز (مخصوص همین حساب کاربری) رمزنگاری می‌شوند و داخل تنظیمات ساده ذخیره نمی‌شوند."
                            if self.app.secrets.secure else "هشدار: روی این سیستم ذخیره‌ی امن در دسترس نیست؛ کلیدها در فایلی با دسترسی محدود نگه‌داری می‌شوند.")
        self.result.setText("")

    def _sync_kind(self, eid: str) -> None:
        """Say plainly whether the chosen connection is official, and keep the 'auto' source offer in step with the engine."""
        cls = ENGINES.get(eid)
        auto_ok = bool(cls and cls.auto_source)
        model = self.src.model()
        item = model.item(0) if hasattr(model, "item") else None
        if item is not None:
            item.setEnabled(auto_ok)
        if not auto_ok and self.src.currentData() == "auto":
            self.src.setCurrentIndex(max(0, self.src.findData("en")))              # also stores the new value through the change signal
        if eid in UNOFFICIAL:
            self.kind.setText("روش اتصال: غیررسمی (بدون کلید). ممکن است تغییر کند، محدود شود یا از کار بیفتد؛ پایداری، رایگان‌ماندن و مجاز بودن استفاده‌ی تجاری تضمین نمی‌شود.")
            self.kind.setObjectName("warn")
        elif eid in ("google_cloud", "deepl_api", "microsoft_api"):
            self.kind.setText("روش اتصال: رسمی (API با کلید). پایدار و دارای شرایط استفاده‌ی مشخص؛ ممکن است هزینه یا سهمیه داشته باشد.")
            self.kind.setObjectName("muted")
        else:
            self.kind.setText("")
            self.kind.setObjectName("muted")
        self.kind.style().unpolish(self.kind)
        self.kind.style().polish(self.kind)

    def _test(self) -> None:
        self.result.setText("در حال آزمایش…")
        set_state(self.result, "")
        self.app.check_engine()

    def _checked(self, ok: bool, msg: str) -> None:
        self.result.setText(msg)
        set_state(self.result, "ok" if ok else "err")
        self.show_health()


class RegionsPage(Page):
    MODES = [("خودکار (پنجره‌ی بازی اگر انتخاب شده باشد)", "auto"), ("فقط پنجره‌ی بازی", "window"), ("کل صفحه / مانیتور", "screen")]

    def __init__(self, app):
        super().__init__("محدوده‌های ترجمه", "هر محدوده مستقل از بازی است و می‌توانید چند محدوده‌ی هم‌زمان داشته باشید")
        self.app = app
        self.owner = label("", "h2")
        self.body.addWidget(self.owner)
        c = Card("منبع تصویر")
        self.mode = QComboBox()
        for lab, v in self.MODES:
            self.mode.addItem(lab, v)
        self.mode.setCurrentIndex(max(0, self.mode.findData(app.settings.get("capture.mode", "auto"))))
        self.mode.currentIndexChanged.connect(lambda: app.settings.set("capture.mode", self.mode.currentData()))
        c.row("روش", self.mode)
        self.win = QComboBox()
        self.win.setEditable(True)
        self.win.setPlaceholderText("پنجره‌ی بازی را انتخاب کنید یا بخشی از عنوان آن را بنویسید")
        self.win.setCurrentText(app.settings.get("capture.window_title", ""))
        self.refresh_btn = QPushButton("به‌روزرسانی")
        self.refresh_btn.clicked.connect(self._load_windows)
        c.row("پنجره‌ی بازی", wide_field(self.win), side_button(self.refresh_btn), stretch_last=False)
        self.win.activated.connect(self._window_picked)
        self.win.lineEdit().editingFinished.connect(self._window_typed)
        self.win_note = label("", "muted", True)
        c.add(self.win_note)
        self.body.addWidget(c)

        r = Card("محدوده‌ها")
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["فعال", "نام", "نوع", "اندازه"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(190)
        self.table.itemChanged.connect(self._item_changed)
        r.add(self.table)
        btns = []
        for text, fn, name in (("محدوده‌ی جدید", lambda: app.begin_selection("region"), "primary"), ("ویرایش جایگاه/اندازه", self._edit, ""),
                               ("تغییر نام", self._rename, ""), ("حذف", self._delete, "danger")):
            b = QPushButton(text)
            if name:
                b.setObjectName(name)
            b.clicked.connect(lambda _=False, f=fn: f())
            btns.append(b)
        r.add(button_grid(btns, 2))
        self.body.addWidget(r)
        app.regions_changed.connect(self.refresh)
        app.profile_changed.connect(self._profile_switched)
        self._load_windows()
        self.refresh()

    def on_show(self) -> None:
        self.refresh()

    def _profile_switched(self) -> None:
        self.win.setCurrentText(self.app.settings.get("capture.window_title", ""))      # each profile has its own game window

    def _load_windows(self) -> None:
        try:
            from ..capture import winutil
            wins = sorted(winutil.list_windows(), key=lambda w: -w.area)
        except Exception:
            wins = []
            self.win_note.setText("فهرست پنجره‌ها فقط روی ویندوز در دسترس است؛ می‌توانید بخشی از عنوان پنجره را دستی بنویسید.")
        else:
            self.win_note.setText("اگر پنجره‌ی بازی در فهرست نبود، بازی را اجرا کنید و «به‌روزرسانی فهرست» را بزنید.")
        keep = self.win.currentText()
        self.win.clear()
        for w in wins:
            self.win.addItem(f"{w.title}   [{w.exe}]", (w.title, w.exe))
        self.win.setCurrentText(keep)

    def _window_picked(self, idx: int) -> None:
        data = self.win.itemData(idx)
        if data:
            title, exe = data
            self.win.setCurrentText(title)
            self.app.settings.set("capture.window_exe", exe, save=False)
            self.app.settings.set("capture.window_title", title)

    def _window_typed(self) -> None:
        t = self.win.currentText().strip()
        if "   [" in t:                                       # a picked list entry's display text
            return
        self.app.settings.set("capture.window_exe", "", save=False)
        self.app.settings.set("capture.window_title", t)

    def refresh(self) -> None:
        self.owner.setText("محدوده‌های پروفایل: " + self.app.profiles.label(self.app.profiles.active()))
        self.table.blockSignals(True)
        regs = self.app.regions.all()
        mons = self.app._monitors()
        client = self.app.capture.client_rect()
        self.table.setRowCount(len(regs))
        for i, r in enumerate(regs):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Checked if r.enabled else Qt.CheckState.Unchecked)
            chk.setData(Qt.ItemDataRole.UserRole, r.id)
            self.table.setItem(i, 0, chk)
            self.table.setItem(i, 1, QTableWidgetItem(r.name))
            self.table.setItem(i, 2, QTableWidgetItem("پنجره‌ی بازی" if r.space == "window" else f"مانیتور {r.monitor + 1}"))
            rect = resolve(r, mons, client)
            self.table.setItem(i, 3, QTableWidgetItem(f"{rect[2]} × {rect[3]} px" if rect else f"{r.w * 100:.0f}% × {r.h * 100:.0f}%"))
            for col in (1, 2, 3):
                self.table.item(i, col).setData(Qt.ItemDataRole.UserRole, r.id)
        self.table.blockSignals(False)

    def _selected_id(self) -> str | None:
        row = selected_row(self.table)
        return self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) if row >= 0 and self.table.item(row, 0) else None

    def _item_changed(self, item) -> None:
        if item.column() == 0:
            rid = item.data(Qt.ItemDataRole.UserRole)
            on = item.checkState() == Qt.CheckState.Checked
            self.app.regions.set_enabled(rid, on)
            if not on:
                self.app.runner.invalidate_region(rid)

    def _edit(self) -> None:
        rid = self._selected_id()
        reg = next((r for r in self.app.regions.all() if r.id == rid), None) if rid else None
        if reg is None:
            return
        rect = resolve(reg, self.app._monitors(), self.app.capture.client_rect())
        self.app.begin_selection("edit", initial=rect, region_id=rid)

    def _rename(self) -> None:
        rid = self._selected_id()
        reg = next((r for r in self.app.regions.all() if r.id == rid), None) if rid else None
        if reg is None:
            return
        name, ok = QInputDialog.getText(self, "تغییر نام", "نام محدوده:", text=reg.name)
        if ok and name.strip():
            reg.name = name.strip()
            self.app.regions.update(reg)
            self.refresh()

    def _delete(self) -> None:
        rid = self._selected_id()
        if rid:
            self.app.runner.invalidate_region(rid)
            self.app.regions.remove(rid)
            self.refresh()
