"""Game profiles page and About page."""
from __future__ import annotations

import platform
import sys

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton)

from .. import APP_NAME, AUTHORS, __version__
from ..core.profiles import DEFAULT_LABEL, ProfileError
from .kit import Card, Page, button_grid, choose, confirm, label

# name, purpose, licence  (licences read from each package's own metadata)
LIBRARIES = [
    ("PySide6 (Qt 6)", "رابط کاربری و پنجره‌ی نمایش ترجمه", "LGPL-3.0 / GPL"),
    ("RapidOCR + مدل‌های PP-OCR", "تشخیص متن روی صفحه (OCR)، کاملاً محلی", "Apache-2.0"),
    ("ONNX Runtime (CPU / DirectML)", "اجرای مدل‌های OCR روی CPU یا کارت گرافیک", "MIT"),
    ("OpenCV (headless)", "پردازش تصویر", "Apache-2.0"),
    ("NumPy", "محاسبات عددی و مقایسه‌ی تصویر", "BSD-3-Clause"),
    ("windows-capture", "ضبط تصویر پنجره و صفحه (Windows Graphics Capture / DXGI)", "MIT"),
    ("mss", "ضبط تصویر صفحه (روش جایگزین)", "MIT"),
    ("Requests", "ارتباط با سرویس‌های ترجمه", "Apache-2.0"),
    ("RapidFuzz", "مقایسه‌ی سریع متن‌ها", "MIT"),
    ("Pillow · Shapely · pyclipper · PyYAML", "وابستگی‌های OCR", "MIT-CMU · BSD-3-Clause · MIT · MIT"),
    ("فونت وزیر (Vazirmatn)", "فونت رابط کاربری و ترجمه", "SIL OFL 1.1"),
]

PERMISSIONS = [
    ("ضبط تصویر صفحه یا پنجره‌ی بازی", "فقط برای خواندن متن (OCR). تصویر هرگز ذخیره یا ارسال نمی‌شود؛ OCR روی همین رایانه انجام می‌شود."),
    ("میانبرهای سراسری صفحه‌کلید", "تا بتوانید داخل بازی ترجمه را روشن/خاموش کنید. فقط همان ترکیب‌هایی که خودتان تعریف کرده‌اید ثبت می‌شود؛ ورودی صفحه‌کلید ضبط نمی‌شود."),
    ("اتصال به اینترنت", "فقط هنگام استفاده از موتور آنلاین (Google، Yandex، Gemini، OpenAI). فقط متنِ شناسایی‌شده ارسال می‌شود. با موتور محلی یا بانک ترجمه نیازی به اینترنت نیست."),
    ("پنجره‌ی شفاف روی صفحه", "برای نمایش ترجمه. کلیک را از خود عبور می‌دهد و فوکوس بازی را نمی‌گیرد."),
    ("ذخیره‌ی فایل‌ها", "تنظیمات، بانک ترجمه، پروفایل‌ها و گزارش خطا در پوشه‌ی داده‌های برنامه (%APPDATA%\\Transia)."),
    ("ذخیره‌ی امن کلید API", "کلیدها با رمزنگاری حساب کاربری ویندوز (DPAPI) نگه‌داری می‌شوند."),
]

NOT_DONE = "انجام نمی‌شود: تزریق کد به بازی، خواندن یا تغییر حافظه‌ی بازی، ارسال تصویر صفحه، و جمع‌آوری آمار استفاده."


class ProfilesPage(Page):
    def __init__(self, app):
        super().__init__("پروفایل‌های بازی", "هر بازی بانک ترجمه، محدوده‌ها، پنجره‌ی بازی، پرامپت و کلمات نادیده‌گرفته‌شده‌ی خودش را دارد")
        self.app = app
        c = Card("پروفایل‌ها")
        self.list = QListWidget()
        self.list.setObjectName("plain")
        self.list.setMinimumHeight(150)
        self.list.setMaximumHeight(210)
        self.list.currentItemChanged.connect(lambda *_: self._selected_changed())
        self.list.itemDoubleClicked.connect(lambda *_: self._activate())
        c.add(self.list)
        self.b_new, self.b_act, self.b_del = QPushButton("پروفایل جدید…"), QPushButton("فعال‌سازی"), QPushButton("حذف…")
        self.b_new.setObjectName("primary")
        self.b_del.setObjectName("danger")
        self.b_new.clicked.connect(self._new)
        self.b_act.clicked.connect(self._activate)
        self.b_del.clicked.connect(self._delete)
        c.add(button_grid([self.b_new, self.b_act, self.b_del], 3))
        self.info = label("", "muted", True)
        c.add(self.info)
        self.body.addWidget(c)

        w = Card("کلمات نادیده‌گرفته‌شده",
                 "کلمه‌ها یا عبارت‌هایی از رابط کاربری بازی (مثل SKIP یا AUTO) که با زیرنویس قاطی می‌شوند. "
                 "این موارد هنگام تشخیص متن حذف می‌شوند و ترجمه نمی‌شوند. هر بار چند مورد را با ویرگول یا خط جدید جدا کنید. "
                 "تنها برای پروفایل انتخاب‌شده اعمال می‌شود.")
        self.words_for = label("", "h2")
        w.add(self.words_for)
        h = QHBoxLayout()
        self.word_in = QLineEdit()
        self.word_in.setPlaceholderText("مثلاً: SKIP, AUTO, Quick Save")
        self.word_in.returnPressed.connect(self._add_words)
        add = QPushButton("افزودن")
        add.clicked.connect(self._add_words)
        h.addWidget(self.word_in, 1)
        h.addWidget(add)
        w.add(h)
        self.words = QListWidget()
        self.words.setObjectName("plain")
        self.words.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.words.setMinimumHeight(110)
        self.words.setMaximumHeight(190)
        w.add(self.words)
        self.b_rm, self.b_clear = QPushButton("حذف انتخاب‌شده‌ها"), QPushButton("پاک‌کردن همه")
        self.b_rm.clicked.connect(self._remove_words)
        self.b_clear.clicked.connect(self._clear_words)
        w.add(button_grid([self.b_rm, self.b_clear], 2))
        self.opt_inline = QCheckBox("حذف در هر جای متن (حتی وسط جمله)")
        self.opt_case = QCheckBox("حساس به حروف بزرگ و کوچک")
        self.opt_inline.toggled.connect(lambda v: self._set_option("inline", v))
        self.opt_case.toggled.connect(lambda v: self._set_option("case", v))
        w.add(self.opt_inline)
        w.add(self.opt_case)
        w.add(label("اگر یکی از این کلمه‌ها در دیالوگ‌های خود بازی هم پیدا می‌شود (مثلاً Auto یا Skip) و نباید حذف شود، "
                    "«حذف در هر جای متن» را خاموش کنید تا فقط خطی حذف شود که کاملاً همان کلمه باشد؛ یا «حساس به حروف» را روشن کنید "
                    "تا فقط همان شکلِ نوشتاری (مثلاً SKIP با حروف بزرگ) نادیده گرفته شود.", "muted", True))
        self.word_msg = label("", "muted", True)
        w.add(self.word_msg)
        self.body.addWidget(w)
        app.profile_changed.connect(self.refresh)
        app.profiles_changed.connect(self.refresh)
        app.regions_changed.connect(self._selected_changed)
        self.refresh()

    def on_show(self) -> None:
        self.refresh()

    # ---- list -----------------------------------------------------------------------------------------------
    def _current(self) -> str | None:
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it is not None else None

    def refresh(self) -> None:
        keep = self._current()
        active = self.app.profiles.active()
        self.list.blockSignals(True)
        self.list.clear()
        for name in [""] + self.app.profiles.names():
            it = QListWidgetItem(self.app.profiles.label(name) + ("   ✓ فعال" if name == active else ""))
            it.setData(Qt.ItemDataRole.UserRole, name)
            self.list.addItem(it)
            if name == (active if keep is None else keep):
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        self._selected_changed()

    def _selected_changed(self) -> None:
        name = self._current()
        pm = self.app.profiles
        if name is None:
            return
        self.b_del.setEnabled(bool(name))
        self.b_act.setEnabled(name != pm.active())
        d = pm.data(name)
        prompt_id = self.app.prompts.by_game.get(name)
        prompt = self.app.prompts.prompts[prompt_id].name if prompt_id in self.app.prompts.prompts else "عمومی"
        win = d.get("window_title") or d.get("window_exe") or "تعیین نشده"
        self.info.setText(f"{self.app.regions.count_for(name)} محدوده   •   {self.app.banks.open(name).count():,} جمله در بانک   •   "
                          f"پنجره‌ی بازی: {win}   •   پرامپت: {prompt}")
        self.words_for.setText(f"برای: {pm.label(name)}")
        self.words.clear()
        for w in pm.ignore_words(name):
            self.words.addItem(w)
        self.b_rm.setEnabled(self.words.count() > 0)
        self.b_clear.setEnabled(self.words.count() > 0)
        inline, case = pm.ignore_options(name)
        for box, val in ((self.opt_inline, inline), (self.opt_case, case)):
            box.blockSignals(True)
            box.setChecked(val)
            box.blockSignals(False)

    # ---- profile actions -------------------------------------------------------------------------------------------
    def _new(self) -> None:
        name, ok = QInputDialog.getText(self, "پروفایل جدید", "نام بازی:")
        if ok and name.strip():
            try:
                self.app.create_profile(name, activate=True)
                self.app.status.emit(f"پروفایل «{name.strip()}» ساخته و فعال شد")
            except ProfileError as exc:
                self.info.setText(str(exc))

    def _activate(self) -> None:
        name = self._current()
        if name is not None:
            self.app.profiles.set_active(name)

    def _delete(self) -> None:
        name = self._current()
        if not name:
            return
        n_regions, n_tm = self.app.regions.count_for(name), self.app.banks.open(name).count()
        choice = choose(self, "حذف پروفایل",
                        f"پروفایل «{name}» حذف شود؟\n\nمحدوده‌ها ({n_regions})، پرامپت اختصاصی و کلمات نادیده‌گرفته‌شده‌ی آن پاک می‌شود.\n"
                        f"بانک ترجمه‌ی این بازی {n_tm:,} جمله دارد؛ می‌توانید آن را نگه دارید یا همراه پروفایل حذف کنید.",
                        ["حذف پروفایل و بانک ترجمه‌اش", "حذف پروفایل (بانک ترجمه بماند)"])
        if choice is None:
            return
        try:
            self.app.delete_profile(name, delete_bank=(choice == 0))
            self.app.status.emit(f"پروفایل «{name}» حذف شد")
        except ProfileError as exc:
            self.info.setText(str(exc))

    def _set_option(self, key: str, value: bool) -> None:
        name = self._current()
        if name is not None:
            self.app.profiles.set_ignore_option(key, value, name)

    # ---- ignore words ---------------------------------------------------------------------------------------------------
    def _add_words(self) -> None:
        name = self._current()
        if name is None:
            return
        added = self.app.profiles.add_ignore_words(self.word_in.text(), name)
        self.word_in.clear()
        self.word_msg.setText(f"{len(added)} مورد اضافه شد." if added else "مورد جدیدی برای افزودن نبود (خالی یا تکراری).")
        self._selected_changed()

    def _remove_words(self) -> None:
        name = self._current()
        sel = [i.text() for i in self.words.selectedItems()]
        if name is not None and sel:
            self.app.profiles.remove_ignore_words(sel, name)
            self.word_msg.setText(f"{len(sel)} مورد حذف شد.")
            self._selected_changed()

    def _clear_words(self) -> None:
        name = self._current()
        n = len(self.app.profiles.ignore_words(name)) if name is not None else 0
        if n and confirm(self, "پاک‌کردن کلمات", f"همه‌ی {n} کلمه‌ی این پروفایل پاک شود؟", yes_text="پاک شود"):
            self.app.profiles.set_data("ignore_words", [], name)
            self.word_msg.setText("همه پاک شد.")
            self._selected_changed()


class AboutPage(Page):
    def __init__(self, app):
        super().__init__("درباره‌ی برنامه")
        self.app = app
        head = Card()
        row = QHBoxLayout()
        logo = QLabel()
        from .main_window import LOGO
        if LOGO.exists():
            logo.setPixmap(QPixmap(str(LOGO)).scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        col = Card()
        col.setStyleSheet("QFrame#card { border: none; background: transparent; }")
        title = label(f"{APP_NAME}", "h1")
        col.add(title)
        col.add(label(f"نسخه {__version__}", "muted"))
        col.add(label("مترجم زنده‌ی متن روی صفحه برای بازی‌ها و برنامه‌ها", ""))
        row.addWidget(logo)
        row.addWidget(col, 1)
        head.add(row)
        self.body.addWidget(head)

        intro = Card("معرفی")
        intro.add(label("این برنامه متن‌های روی صفحه‌ی بازی یا هر برنامه‌ای را با OCR می‌خواند، ترجمه می‌کند و ترجمه‌ی فارسی را همان لحظه روی صفحه نشان می‌دهد؛ "
                        "بدون دست‌بردن در خود بازی. ترجمه‌ها جمله‌به‌جمله ذخیره می‌شوند تا جمله‌ی تکراری هرگز دوباره ترجمه نشود و بدون اینترنت هم قابل استفاده باشد.", "", True))
        intro.row("سازندگان", label("FarjadShp (Ali) و Claude"))
        self.body.addWidget(intro)

        feats = Card("قابلیت‌های اصلی")
        for t in ("ترجمه‌ی زنده با چند محدوده‌ی هم‌زمان، و ترجمه‌ی یک‌باره با میانبر",
                  "موتورها: Google، Yandex (بدون کلید)، Gemini، OpenAI و هوش مصنوعی محلی (Ollama / LM Studio)",
                  "بانک ترجمه‌ی جمله‌به‌جمله با ویرایش، خروجی/ورودی و اشتراک‌گذاری",
                  "پروفایل بازی: بانک، محدوده‌ها، پنجره‌ی بازی، پرامپت و کلمات نادیده‌گرفته‌شده‌ی مخصوص هر بازی",
                  "رنگی‌کردن نام شخصیت‌ها و کنترل کامل ظاهر زیرنویس (فونت وزیر، دورخط، پس‌زمینه)",
                  "پرامپت اختصاصی برای موتورهای هوش مصنوعی، و میانبرهای قابل تنظیم"):
            feats.add(label("•  " + t, "", True))
        self.body.addWidget(feats)

        perm = Card("دسترسی‌ها و دلیل نیاز به هرکدام", "برنامه از ویندوز فقط به موارد زیر دسترسی دارد:")
        for name, why in PERMISSIONS:
            perm.add(label(f"<b>{name}</b><br>{why}", "", True))
        perm.add(label(NOT_DONE, "muted", True))
        self.body.addWidget(perm)

        tech = Card("اطلاعات فنی")
        self.tech_text = label("", "", True)
        self.tech_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        tech.add(self.tech_text)
        b1, b2 = QPushButton("باز کردن پوشه‌ی داده‌ها"), QPushButton("کپی اطلاعات فنی")
        b1.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(app.dir))))
        b2.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.tech_plain()))
        tech.add(button_grid([b1, b2], 2))
        self.body.addWidget(tech)

        libs = Card("کتابخانه‌ها و پروژه‌های متن‌باز", "این برنامه روی پروژه‌های متن‌باز زیر ساخته شده است؛ مجوز هرکدام کنارش آمده:")
        rows = "".join(f"<tr><td style='padding:3px 8px'><b>{n}</b></td><td style='padding:3px 8px'>{u}</td>"
                       f"<td style='padding:3px 8px' dir='ltr'>{l}</td></tr>" for n, u, l in LIBRARIES)
        t = label(f"<table width='100%'>{rows}</table>", "", True)
        t.setTextFormat(Qt.TextFormat.RichText)
        libs.add(t)
        libs.add(label("سرویس‌های ترجمه‌ی Google، Yandex، Gemini و OpenAI متعلق به شرکت‌های خودشان هستند و استفاده از آن‌ها مشمول شرایط همان سرویس‌هاست.", "muted", True))
        self.body.addWidget(libs)
        app.ocr_ready.connect(lambda _: self.refresh())
        self.refresh()

    def tech_plain(self) -> str:
        from PySide6 import __version__ as pyside
        a = self.app
        return "\n".join([f"{APP_NAME} {__version__}", f"Python {sys.version.split()[0]}  •  PySide6 {pyside}", f"{platform.platform()}",
                          f"OCR: {a.ocr_summary or '—'}", f"Capture: {getattr(a.capture, 'active', '') or '—'}",
                          f"Data: {a.dir}"])

    def refresh(self) -> None:
        self.tech_text.setText(self.tech_plain().replace("\n", "<br>"))

    def on_show(self) -> None:
        self.refresh()
