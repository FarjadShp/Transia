"""Game profiles page and About page."""
from __future__ import annotations

import platform
import sys

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QHBoxLayout, QVBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton)

from .. import APP_NAME, AUTHORS, __version__
from ..core import libinfo
from ..core.profiles import DEFAULT_LABEL, ProfileError
from ..core.updater import RELEASES_URL
from ..i18n import tr, trf
from .kit import Card, Page, button_grid, choose, confirm, label

PERMISSIONS = [
    ("ضبط تصویر صفحه یا پنجره‌ی بازی", "فقط برای خواندن متن (OCR). تصویر هرگز ذخیره یا ارسال نمی‌شود؛ OCR روی همین رایانه انجام می‌شود."),
    ("میانبرهای سراسری صفحه‌کلید", "تا بتوانید داخل بازی ترجمه را روشن/خاموش کنید. فقط همان ترکیب‌هایی که خودتان تعریف کرده‌اید ثبت می‌شود؛ ورودی صفحه‌کلید ضبط نمی‌شود."),
    ("اتصال به اینترنت", "فقط هنگام استفاده از موتور آنلاین ترجمه یا گفتار (Google، Yandex، Gemini، OpenAI، Edge TTS، Azure) یا هنگام «بررسی به‌روزرسانی» و دانلودِ مدلِ آفلاین به درخواست خودتان. فقط متنِ شناسایی‌شده یا ترجمه‌شده ارسال می‌شود. با موتور محلی یا بانک ترجمه نیازی به اینترنت نیست."),
    ("پخش صدا", "فقط وقتی «استودیوی گفتار» را روشن کرده باشید؛ صدای تولیدشده در کش پوشه‌ی داده‌ها نگه‌داری می‌شود و از تنظیمات قابل پاک‌کردن است."),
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
        col.add(label("مترجم زنده‌ی متن روی صفحه برای بازی‌ها و برنامه‌ها", "", True))
        row.addWidget(logo)
        row.addWidget(col, 1)
        head.add(row)
        self.body.addWidget(head)

        # update check lives in the header card (left side, where the logo/title row had free space)
        upbox = QVBoxLayout()
        upbox.setSpacing(8)
        upbox.setContentsMargins(0, 14, 0, 0)                       # a little lower than the card's top edge
        self.up_msg = label(f"نسخه‌ی فعلی: {__version__}", "muted", True)
        self.up_msg.setMinimumHeight(self.up_msg.fontMetrics().lineSpacing() * 3 + 6)   # fixed room for a 3-line status: no height jumps
        self.up_msg.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        upbox.addWidget(self.up_msg)
        self.b_check = QPushButton("بررسی به‌روزرسانی")
        self.b_open = QPushButton("مشاهده و دریافت نسخه جدید")
        self.b_open.setObjectName("primary")
        self.b_open.hide()
        _keep = self.b_open.sizePolicy()
        _keep.setRetainSizeWhenHidden(True)                         # showing/hiding it must not change the card height
        self.b_open.setSizePolicy(_keep)
        self.b_check.clicked.connect(lambda: app.updates.check())
        self.b_open.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(RELEASES_URL)))
        self.auto_up = QCheckBox("خودکار")
        self.auto_up.setToolTip("هنگام اجرای برنامه، نسخه‌ی جدید به‌صورت خودکار بررسی شود (پیش‌فرض: خاموش)")
        self.auto_up.setChecked(bool(app.settings.get("updates.auto_check", False)))
        self.auto_up.toggled.connect(lambda v: app.settings.set("updates.auto_check", bool(v)))
        line = QHBoxLayout()
        line.addWidget(self.auto_up)
        line.addWidget(self.b_check, 1)
        upbox.addLayout(line)
        upbox.addWidget(self.b_open)
        upbox.addStretch(1)
        row.addLayout(upbox, 1)
        self.ver_lab = self.up_msg                                  # (kept name: the status line starts with the current version)
        app.updates.busy_changed.connect(self._up_busy)
        app.updates.finished.connect(self._up_done)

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

        self.libs = Card("کتابخانه‌ها و پروژه‌های متن‌باز", "نسخه‌ها از بسته‌های نصب‌شده‌ی همین اجرا خوانده می‌شوند؛ مجوز و پیوند هرکدام کنارش آمده:")
        self.libs_html = label("", "", True)
        self.libs_html.setTextFormat(Qt.TextFormat.RichText)
        self.libs_html.setOpenExternalLinks(True)
        self.libs.add(self.libs_html)
        self.libs_missing = label("", "muted", True)
        self.libs.add(self.libs_missing)
        self.body.addWidget(self.libs)
        self.internal = Card("بخش‌های ساخته‌شده توسط Transia", "این‌ها کتابخانه‌ی شخص ثالث نیستند؛ کدشان بخشی از خود برنامه است:")
        self.internal_html = label("", "", True)
        self.internal_html.setTextFormat(Qt.TextFormat.RichText)
        self.internal.add(self.internal_html)
        self.body.addWidget(self.internal)
        self.services = Card("سرویس‌های خارجی", "این سرویس‌ها کتابخانه‌ی نصب‌شده نیستند؛ فقط در صورت استفاده‌ی شما و با کلید/درخواست خودتان به آن‌ها وصل می‌شویم و مشمول شرایط خود شرکت‌ها هستند:")
        self.services_html = label("", "", True)
        self.services_html.setTextFormat(Qt.TextFormat.RichText)
        self.services.add(self.services_html)
        self.body.addWidget(self.services)
        self.dl = Card("اجزای اختیاری قابل‌دانلود", "جزو Transia نیستند؛ فقط با درخواست شما در پوشه‌ی داده‌ها نصب می‌شوند و در فایل اجرایی برنامه قرار ندارند:")
        self.dl_html = label("", "", True)
        self.dl_html.setTextFormat(Qt.TextFormat.RichText)
        self.dl_html.setOpenExternalLinks(True)
        self.dl.add(self.dl_html)
        self.body.addWidget(self.dl)
        self.notice = Card("اطلاعیه‌های حقوقی")
        self.notice_lab = label("", "muted", True)
        self.notice.add(self.notice_lab)
        self.body.addWidget(self.notice)
        app.ocr_ready.connect(lambda _: self.refresh())
        self.refresh()

    # ---- updates -------------------------------------------------------------------------------------------------
    def _up_busy(self, busy: bool) -> None:
        # The button must stay enabled: disabling the focused button makes Qt move the focus to the next focusable widget
        # (far below, in this page) and the scroll area then scrolls there. UpdateController ignores a second click while busy.
        if busy:
            self.up_msg.setText("در حال بررسی GitHub…")

    def _up_done(self, res) -> None:
        self.b_open.setVisible(res.status == "available")
        if res.status == "available":
            self.up_msg.setText(f"نسخه‌ی جدید در دسترس است.\nنسخه‌ی فعلی: {res.current}    نسخه‌ی جدید: {res.latest}")
        elif res.status == "up_to_date":
            self.up_msg.setText("برنامه‌ی شما به‌روز است.")
        else:
            self.up_msg.setText(res.message or "بررسی نسخه ناموفق بود.")

    # ---- technology tables (data comes from core/libinfo.py) ---------------------------------------------------------------
    def _fill_tech(self) -> None:
        td = "style='padding:3px 8px'"
        rows_, missing = libinfo.collect()
        rows = []
        for r in rows_:
            link = f"<a href='{r.home}'>{r.home.replace('https://', '')}</a>"
            note = f"<br><i>{tr(r.lib.note)}</i>" if r.lib.note else ""
            rows.append(f"<tr><td {td}><b>{r.lib.name}</b></td><td {td} dir='ltr'>{r.version}</td><td {td}>{tr(r.lib.purpose)}{note}</td>"
                        f"<td {td} dir='ltr'>{r.license}</td><td {td} dir='ltr'>{link}</td></tr>")
        from pathlib import Path
        font = Path(__file__).resolve().parent.parent / "assets" / "fonts" / "Vazirmatn-Regular.ttf"
        fl = libinfo.FONT_LIB
        rows.append(f"<tr><td {td}><b>{fl.name}</b></td><td {td} dir='ltr'>{libinfo.font_version(font) or '—'}</td><td {td}>{tr(fl.purpose)}</td>"
                    f"<td {td} dir='ltr'>{fl.license}</td><td {td} dir='ltr'><a href='{fl.home}'>{fl.home.replace('https://', '')}</a></td></tr>")
        head = f"<tr><th {td}>{tr('نام')}</th><th {td}>{tr('نسخه')}</th><th {td}>{tr('کاربرد')}</th><th {td}>{tr('مجوز')}</th><th {td}>{tr('پیوند')}</th></tr>"
        self.libs_html.setText(f"<table width='100%'>{head}{''.join(rows)}</table>")
        self.libs_missing.setText("در این محیط نصب نیستند (و پس فعال هم نیستند): " + tr("، ").join(m.name + (tr(" (فقط ویندوز)") if m.platform else "") for m in missing) if missing else "")
        self.libs_missing.setVisible(bool(missing))
        self.internal_html.setText("<br>".join(f"•  <b>{tr(n)}</b> — {tr(d)}" for n, d in libinfo.INTERNAL))
        self.services_html.setText("<br>".join(f"•  <b>{tr(n)}</b> — {tr(d)}" for n, d in libinfo.SERVICES))
        rt = getattr(getattr(self.app, "speech", None), "engines", {}).get("piper")
        info = rt.rt.info() if rt is not None and rt.rt.is_installed() else None
        prow = libinfo.piper_runtime_rows(info)
        if prow:
            self.dl_html.setText("<table width='100%'>" + "".join(
                f"<tr><td {td}><b>{n}</b></td><td {td} dir='ltr'>{v}</td><td {td} dir='ltr'>{l}</td><td {td} dir='ltr'><a href='{u}'>{u.replace('https://', '')}</a></td></tr>"
                for n, v, l, u in prow) + "</table>")
        else:
            self.dl_html.setText("موتور Piper نصب نیست (از «استودیوی گفتار ← مدل‌های آفلاین» قابل نصب است). پس از نصب، نسخه و مجوز واقعی اینجا نمایش داده می‌شود.")
        active = {r.lib.name for r in rows_}
        notes = ["کتابخانه‌ها هرکدام تحت مجوز خودشان به‌کار رفته‌اند؛ متن کامل مجوزها همراه خود بسته‌ها (فایل‌های metadata / LICENSE) موجود است. "
                 "PySide6 با مجوز LGPL-3.0 استفاده می‌شود و کاربر می‌تواند آن را با نسخه‌ی دیگری جایگزین کند."]
        if "edge-tts" in active:
            notes.append("edge-tts تحت LGPL-3.0 و به‌صورت کتابخانه‌ی جداگانه‌ی قابل‌جایگزینی استفاده می‌شود؛ سرویس Edge TTS متعلق به مایکروسافت و غیررسمی است.")
        notes.append("Piper با مجوز GPL-3.0-or-later منتشر شده است. Transia آن را داخل بسته‌ی اصلی قرار نمی‌دهد و فقط به درخواست شما از منابع رسمی دانلود و در فرایندی جدا اجرا می‌کند؛ "
                     "متن مجوز همراه بسته‌ی نصب‌شده است. اینکه این روش توزیع/اجرا با GPL و مجوز خود Transia سازگار است یا نه، هنوز تصمیم حقوقی جداگانه می‌خواهد و در اینجا ادعا نمی‌شود. "
                     "مدل‌های صوتی هرکدام مجوز مستقل دارند (کارت مدل کنار هر مدل ذخیره می‌شود).")
        self.notice_lab.setText("\n\n".join(notes))

    def tech_plain(self) -> str:
        from PySide6 import __version__ as pyside
        a = self.app
        return "\n".join([f"{APP_NAME} {__version__}", f"Python {sys.version.split()[0]}  •  PySide6 {pyside}", f"{platform.platform()}",
                          f"OCR: {a.ocr_summary or '—'}", f"Capture: {getattr(a.capture, 'active', '') or '—'}",
                          f"Data: {a.dir}"])

    def refresh(self) -> None:
        self.tech_text.setText(self.tech_plain().replace("\n", "<br>"))
        self._fill_tech()

    def on_show(self) -> None:
        self.refresh()
