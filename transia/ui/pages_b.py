"""Appearance, Prompts, Translation memory, Hotkeys and General pages."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
                               QSpinBox, QTableWidget, QTableWidgetItem)

from .. import APP_NAME, AUTHORS, __version__
from ..core.config import DEFAULTS
from ..core.engine_factory import ENGINE_LABELS
from ..engines import ENGINES
from ..core.hotkeys import find_conflicts, parse_hotkey
from ..core.profiles import MAX_PHRASE
from ..core.prompts import DEFAULT_STYLE_PROMPT, PROTOCOL_SUFFIX
from ..core.service import BlockResult, SentenceResult
from ..core.tm import TMError
from ..overlay.manager import build_segments
from ..overlay.render import render_subtitle
from ..overlay.style import SubtitleStyle
from ..i18n import i18n, tr, trf
from .theme import MODES
from .kit import (Card, ColorButton, HotkeyEdit, LabeledSlider, Page, PreviewLabel, button_grid, confirm, label, selected_row, selected_rows,
                  set_state, uniform_controls, wide_field)

SAMPLE_SPEAKER, SAMPLE_TEXT = "JASON", "کجا داری می‌ری؟ همین‌جا بمون، الان برمی‌گردم و همه‌چیز رو توضیح می‌دم."


class AppearancePage(Page):
    def __init__(self, app):
        super().__init__("ظاهر زیرنویس", "همه‌ی تغییرات هم‌زمان روی پیش‌نمایش و روی ترجمه‌های روی صفحه اعمال می‌شود")
        self.app, st = app, app.settings
        self.preview = PreviewLabel()
        pc = Card("پیش‌نمایش (اندازه‌ی واقعی در ۱۰۸۰p)")
        pc.add(self.preview)
        h = QHBoxLayout()
        self.bg_pick = QComboBox()
        for lab, v in (("پس‌زمینه‌ی روشن", "#c9c3a8"), ("پس‌زمینه‌ی سبز بازی", "#3b5d3a"), ("پس‌زمینه‌ی تیره", "#15171c")):
            self.bg_pick.addItem(lab, v)
        self.bg_pick.currentIndexChanged.connect(self._redraw)
        show = QPushButton("نمایش آزمایشی روی صفحه")
        show.clicked.connect(self._show_on_screen)
        h.addWidget(self.bg_pick)
        h.addWidget(show)
        h.addStretch(1)
        pc.add(h)
        self.body.addWidget(pc)

        t = Card("متن")
        self.size = LabeledSlider(12, 120, 1, st.get("style.size", 28), "{:.0f}px")
        self.weight = LabeledSlider(100, 900, 100, st.get("style.weight", 600), "{:.0f}")
        self.spacing = LabeledSlider(1.0, 2.4, 0.05, st.get("style.line_spacing", 1.55), "{:.2f}")
        self.align = QComboBox()
        for lab, v in (("وسط‌چین", "center"), ("راست‌چین", "right"), ("چپ‌چین", "left")):
            self.align.addItem(lab, v)
        self.align.setCurrentIndex(max(0, self.align.findData(st.get("style.align", "center"))))
        self.color = ColorButton(st.get("style.text_color", "#ffffff"))
        self.pos = QComboBox()
        for lab, v in (("روی متن اصلی (پوشاندن)", "cover"), ("زیر متن اصلی", "below"), ("بالای متن اصلی", "above"), ("پایین صفحه (ثابت)", "fixed_bottom")):
            self.pos.addItem(lab, v)
        self.pos.setCurrentIndex(max(0, self.pos.findData(st.get("style.position", "cover"))))
        self.autoscale = QCheckBox("اندازه‌ی متن با رزولوشن مانیتور تنظیم شود (مبنا ۱۰۸۰p)")
        self.autoscale.setChecked(bool(st.get("style.auto_scale", True)))
        t.row("فونت", label("وزیر (Vazirmatn)"))
        t.row("اندازه", self.size)
        t.row("ضخامت", self.weight)
        t.row("فاصله‌ی خطوط", self.spacing)
        t.row("چینش", self.align)
        t.row("رنگ متن", self.color)
        t.row("موقعیت نمایش", self.pos)
        t.add(self.autoscale)
        self.body.addWidget(t)

        b = Card("پس‌زمینه")
        self.bg_on = QCheckBox("نمایش پس‌زمینه")
        self.bg_on.setChecked(bool(st.get("style.background.enabled", False)))
        self.bg_color = ColorButton(st.get("style.background.color", "#000000"))
        self.bg_op = LabeledSlider(0, 1, 0.05, st.get("style.background.opacity", 0.55), "{:.2f}")
        b.add(self.bg_on)
        b.row("رنگ", self.bg_color)
        b.row("شفافیت", self.bg_op)
        self.body.addWidget(b)

        o = Card("دورخط (Outline)")
        self.ol_on = QCheckBox("نمایش دورخط")
        self.ol_on.setChecked(bool(st.get("style.outline.enabled", True)))
        self.ol_color = ColorButton(st.get("style.outline.color", "#000000"))
        self.ol_w = LabeledSlider(0, 10, 0.5, st.get("style.outline.width", 3), "{:g}px")
        self.ol_op = LabeledSlider(0, 1, 0.05, st.get("style.outline.opacity", 1.0), "{:.2f}")
        o.add(self.ol_on)
        o.row("رنگ", self.ol_color)
        o.row("ضخامت", self.ol_w)
        o.row("شفافیت", self.ol_op)
        self.body.addWidget(o)

        sp = Card("رنگ نام شخصیت‌ها", "مثال: «JASON: Where are you going?» — نام با رنگ جدا نمایش داده می‌شود. نام‌های جدید رنگ خودکار پایدار می‌گیرند.")
        self.sp_on = QCheckBox("رنگی‌کردن نام شخصیت‌ها")
        self.sp_on.setChecked(bool(st.get("speakers.enabled", True)))
        sp.add(self.sp_on)
        self.sp_sep = QCheckBox("تشخیص نام با خط جداکننده")
        self.sp_sep.setChecked(bool(st.get("speakers.detect_separator", True)))
        sp.add(self.sp_sep)
        sp.add(label("برای بازی‌هایی که نام را در یک خط جدا و با یک خط افقی (-----) بالای دیالوگ می‌نویسند. اگر در بازی شما باعث تشخیص اشتباه نام یا بُرش دیالوگ شد، خاموشش کنید.", "muted", True))
        self.sp_table = QTableWidget(0, 2)
        self.sp_table.setHorizontalHeaderLabels(["نام", "رنگ"])
        self.sp_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.sp_table.verticalHeader().setVisible(False)
        self.sp_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sp_table.setMaximumHeight(170)
        sp.add(self.sp_table)
        h2 = QHBoxLayout()
        add, rem = QPushButton("افزودن نام"), QPushButton("حذف")
        add.clicked.connect(self._sp_add)
        rem.clicked.connect(self._sp_remove)
        h2.addWidget(add)
        h2.addWidget(rem)
        h2.addStretch(1)
        sp.add(h2)
        self.body.addWidget(sp)

        ov = Card("نمایش روی صفحه")
        self.excl = QCheckBox("ترجمه در ضبط/OBS دیده نشود (جلوی خواندن ترجمه توسط خود OCR را هم می‌گیرد)")
        self.excl.setChecked(bool(st.get("overlay.exclude_from_capture", True)))
        ov.add(self.excl)
        self.body.addWidget(ov)

        def bind(widget, signal, key, getter):
            getattr(widget, signal).connect(lambda *_: (st.set(key, getter()), self._redraw()))
        bind(self.size, "changed", "style.size", lambda: int(self.size.value()))
        bind(self.weight, "changed", "style.weight", lambda: int(self.weight.value()))
        bind(self.spacing, "changed", "style.line_spacing", lambda: self.spacing.value())
        bind(self.align, "currentIndexChanged", "style.align", lambda: self.align.currentData())
        bind(self.color, "changed", "style.text_color", lambda: self.color.color())
        bind(self.pos, "currentIndexChanged", "style.position", lambda: self.pos.currentData())
        bind(self.autoscale, "toggled", "style.auto_scale", lambda: self.autoscale.isChecked())
        bind(self.bg_on, "toggled", "style.background.enabled", lambda: self.bg_on.isChecked())
        bind(self.bg_color, "changed", "style.background.color", lambda: self.bg_color.color())
        bind(self.bg_op, "changed", "style.background.opacity", lambda: self.bg_op.value())
        bind(self.ol_on, "toggled", "style.outline.enabled", lambda: self.ol_on.isChecked())
        bind(self.ol_color, "changed", "style.outline.color", lambda: self.ol_color.color())
        bind(self.ol_w, "changed", "style.outline.width", lambda: self.ol_w.value())
        bind(self.ol_op, "changed", "style.outline.opacity", lambda: self.ol_op.value())
        bind(self.sp_on, "toggled", "speakers.enabled", lambda: self.sp_on.isChecked())
        bind(self.sp_sep, "toggled", "speakers.detect_separator", lambda: self.sp_sep.isChecked())
        bind(self.excl, "toggled", "overlay.exclude_from_capture", lambda: self.excl.isChecked())
        self._sp_fill()
        self._redraw()

    # ---- preview ---------------------------------------------------------------------------------------
    def _redraw(self) -> None:
        st = SubtitleStyle.from_settings(self.app.settings.get)
        colors = self.app.colors
        colors.enabled = bool(self.app.settings.get("speakers.enabled", True))
        W, H = 760, 200
        canvas = QImage(W, H, QImage.Format.Format_ARGB32_Premultiplied)
        base = QColor(self.bg_pick.currentData())
        g = QLinearGradient(0, 0, W, H)
        g.setColorAt(0, base.lighter(125))
        g.setColorAt(1, base.darker(130))
        p = QPainter(canvas)
        p.fillRect(0, 0, W, H, g)
        img = render_subtitle(build_segments(SAMPLE_SPEAKER, SAMPLE_TEXT, colors), st, int(W * 0.94), 1.0)   # real size at 1080p
        p.drawImage((W - img.width()) // 2, max(4, (H - img.height()) // 2), img)
        p.end()
        self.preview.set_source(QPixmap.fromImage(canvas))

    def on_show(self) -> None:
        self._sp_fill()
        self._redraw()

    def _show_on_screen(self) -> None:
        mons = self.app._monitors()
        m = mons[0]
        rect = (m.left + int(m.width * 0.2), m.top + int(m.height * 0.78), int(m.width * 0.6), int(m.height * 0.1))
        res = BlockResult(SAMPLE_SPEAKER, [SentenceResult("sample", SAMPLE_TEXT, "engine")])
        self.app.overlay.show("once_preview", res, rect, "")

    # ---- speakers ------------------------------------------------------------------------------------------
    def _sp_fill(self) -> None:
        cols = self.app.settings.get("speakers.colors", {}) or {}
        self.sp_table.setRowCount(len(cols))
        for i, (name, color) in enumerate(cols.items()):
            self.sp_table.setItem(i, 0, QTableWidgetItem(name))
            b = ColorButton(color)
            b.changed.connect(lambda c, n=name: self._sp_set(n, c))
            self.sp_table.setCellWidget(i, 1, b)

    def _sp_set(self, name: str, color: str) -> None:
        cols = dict(self.app.settings.get("speakers.colors", {}) or {})
        cols[name] = color
        self.app.settings.set("speakers.colors", cols)
        self._redraw()

    def _sp_add(self) -> None:
        name, ok = QInputDialog.getText(self, "نام شخصیت", "نام (همان‌طور که در بازی نوشته می‌شود):")
        if ok and name.strip():
            self._sp_set(name.strip(), self.app.colors.color_for(name.strip()) or "#4fd1ff")
            self._sp_fill()

    def _sp_remove(self) -> None:
        row = selected_row(self.sp_table)
        if row >= 0:
            name = self.sp_table.item(row, 0).text()
            cols = dict(self.app.settings.get("speakers.colors", {}) or {})
            cols.pop(name, None)
            self.app.settings.set("speakers.colors", cols)
            self._sp_fill()
            self._redraw()


class PromptsPage(Page):
    def __init__(self, app):
        super().__init__("هوش مصنوعی و پرامپت", "پرامپت فقط روی موتورهای هوش مصنوعی (Gemini، OpenAI، محلی) اثر دارد")
        self.app = app
        self.banner = Card()
        self.banner_text = label("", "warn", True)
        self.banner.add(self.banner_text)
        self.body.addWidget(self.banner)
        c = Card("پرامپت‌ها")
        self.list = QListWidget()
        self.list.setObjectName("plain")
        self.list.setMaximumHeight(130)
        self.list.currentItemChanged.connect(self._load)
        c.add(self.list)
        self.editor = QPlainTextEdit()
        self.editor.setMinimumHeight(210)
        c.add(self.editor)
        c.add(label("متغیرهای قابل استفاده: {source_language} {target_language} {game_line} {glossary_block} {context_block}\n"
                    "فرمت پاسخ (JSON با شناسه‌ی هر جمله) خودکار به انتهای پرامپت اضافه می‌شود و قابل خراب‌شدن نیست:", "muted", True))
        self.proto = QPlainTextEdit(PROTOCOL_SUFFIX.strip())
        self.proto.setReadOnly(True)
        self.proto.setMaximumHeight(90)
        c.add(self.proto)
        h = QHBoxLayout()
        self.b_new, self.b_save, self.b_del = QPushButton("پرامپت جدید (از پیش‌فرض)"), QPushButton("ذخیره تغییرات"), QPushButton("حذف")
        self.b_save.setObjectName("primary")
        self.b_del.setObjectName("danger")
        self.b_new.clicked.connect(self._new)
        self.b_save.clicked.connect(self._save)
        self.b_del.clicked.connect(self._delete)
        for b in (self.b_new, self.b_save, self.b_del):
            h.addWidget(b)
        h.addStretch(1)
        c.add(h)
        self.body.addWidget(c)

        a = Card("استفاده از پرامپت")
        self.active = QComboBox()
        self.engine_pick, self.engine_prompt = QComboBox(), QComboBox()
        for eid, lab in ENGINE_LABELS.items():
            if getattr(ENGINES.get(eid), "uses_prompt", False):             # Google / Yandex cannot take a prompt: not offered
                self.engine_pick.addItem(lab, eid)
        self.game_label = label("")
        self.game_prompt = QComboBox()
        a.row("پرامپت عمومی", self.active)
        a.row("پرامپت برای موتور", self.engine_pick, self.engine_prompt)
        a.row("پرامپت برای بازی", self.game_label, self.game_prompt)
        self.assign_note = label("", "muted", True)
        a.add(self.assign_note)
        self.body.addWidget(a)
        app.settings.on_change(lambda k: self._banner() if k == "general.engine" else None)
        self._banner()
        self.active.activated.connect(self._set_active)
        self.engine_pick.currentIndexChanged.connect(self._sync_assign)
        self.engine_prompt.activated.connect(self._set_engine)
        self.game_prompt.activated.connect(self._set_game)
        self.reload()

    def on_show(self) -> None:
        self._banner()
        self.reload()

    def _banner(self) -> None:
        eid = self.app.settings.get("general.engine", "")
        ai = bool(getattr(ENGINES.get(eid), "uses_prompt", False))
        self.banner.setVisible(not ai)
        self.banner_text.setText(f"موتور فعلی ({ENGINE_LABELS.get(eid, eid)}) از پرامپت پشتیبانی نمی‌کند. پرامپت‌ها فقط هنگام استفاده از موتورهای هوش مصنوعی (Gemini، OpenAI، هوش مصنوعی محلی) اعمال می‌شوند.")

    def _store(self):
        return self.app.prompts

    def reload(self, select: str | None = None) -> None:
        ps = self._store()
        cur = select or (self.list.currentItem().data(Qt.ItemDataRole.UserRole) if self.list.currentItem() else ps.active_id)
        self.list.blockSignals(True)
        self.list.clear()
        for p in ps.prompts.values():
            it = QListWidgetItem(p.name + ("  (پیش‌فرض، فقط‌خواندنی)" if p.builtin else ""))
            it.setData(Qt.ItemDataRole.UserRole, p.id)
            self.list.addItem(it)
            if p.id == cur:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        self._load()
        for combo in (self.active, self.engine_prompt, self.game_prompt):
            combo.clear()
            for p in ps.prompts.values():
                combo.addItem(p.name, p.id)
        self.active.setCurrentIndex(max(0, self.active.findData(ps.active_id)))
        self.game_label.setText(self.app.profiles.label(self.app.profiles.active()))
        self._sync_assign()

    def _current_id(self) -> str | None:
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _load(self, *_):
        pid = self._current_id()
        p = self._store().prompts.get(pid) if pid else None
        if p:
            self.editor.setPlainText(p.text)
            self.editor.setReadOnly(p.builtin)
            self.b_save.setEnabled(not p.builtin)
            self.b_del.setEnabled(not p.builtin)

    def _new(self) -> None:
        name, ok = QInputDialog.getText(self, "پرامپت جدید", "نام پرامپت:")
        if ok and name.strip():
            p = self._store().add(name.strip(), DEFAULT_STYLE_PROMPT)
            self.reload(p.id)

    def _save(self) -> None:
        pid = self._current_id()
        if pid and not self._store().prompts[pid].builtin:
            self._store().update(pid, text=self.editor.toPlainText())
            self.assign_note.setText("ذخیره شد ✓")

    def _delete(self) -> None:
        pid = self._current_id()
        if pid and not self._store().prompts[pid].builtin:
            self._store().delete(pid)
            self.reload()

    def _set_active(self) -> None:
        self._store().active_id = self.active.currentData()
        self._store().save()

    def _sync_assign(self) -> None:
        ps = self._store()
        pid = ps.by_engine.get(self.engine_pick.currentData())
        self.engine_prompt.setCurrentIndex(max(0, self.engine_prompt.findData(pid or ps.active_id)))
        game = self.app.settings.get("general.game", "")
        self.game_prompt.setEnabled(bool(game))
        self.game_prompt.setCurrentIndex(max(0, self.game_prompt.findData(ps.by_game.get(game) or ps.active_id)))
        self.assign_note.setText("اولویت: پرامپت بازی ← پرامپت موتور ← پرامپت عمومی")

    def _set_engine(self) -> None:
        self._store().by_engine[self.engine_pick.currentData()] = self.engine_prompt.currentData()
        self._store().save()

    def _set_game(self) -> None:
        game = self.app.settings.get("general.game", "")
        if game:
            self._store().by_game[game] = self.game_prompt.currentData()
            self._store().save()


class TMPage(Page):
    COLS = ["متن اصلی", "ترجمه", "موتور", "مدل", "تاریخ", "استفاده", "دستی"]
    PAGE = 200
    _loaded = Signal(int, object, int, int)               # token, rows, total matches, offset

    def __init__(self, app):
        super().__init__("بانک ترجمه", "ذخیره‌ی جمله‌به‌جمله؛ جمله‌ی تکراری هرگز دوباره ترجمه نمی‌شود")
        self.app, self.offset, self.total = app, 0, 0
        self._token, self.busy = 0, False
        c = Card("بانک")
        self.bank = QComboBox()
        self.bank.currentIndexChanged.connect(lambda: self._reset())
        self.count = label("", "muted")
        c.row("بانک", wide_field(self.bank), self.count, stretch_last=False)
        self.search = QLineEdit()
        self.search.setPlaceholderText("جستجو در متن اصلی و ترجمه…")
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self._reset)
        self.search.textChanged.connect(lambda _: self._debounce.start())
        c.add(self.search)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (2, 3, 4, 5, 6):                           # small columns take what they need; the two texts get the rest
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(280)
        self.table.itemChanged.connect(self._edited)
        c.add(self.table)

        pager = QHBoxLayout()
        self.b_prev, self.b_next = QPushButton("‹ صفحه‌ی قبلی"), QPushButton("صفحه‌ی بعدی ›")
        self.b_refresh = QPushButton("⟳ به‌روزرسانی")
        self.page_label = label("", "muted")
        self.b_prev.clicked.connect(self._prev)
        self.b_next.clicked.connect(self._next)
        self.b_refresh.clicked.connect(self.refresh)
        for w in (self.b_next, self.page_label, self.b_prev):
            pager.addWidget(w)
        pager.addStretch(1)
        pager.addWidget(self.b_refresh)
        c.add(pager)
        self.loading = label("", "muted")
        c.add(self.loading)

        self.b_del, self.b_json, self.b_sqlite, self.b_import, self.b_reset, self.b_ignore = (
            QPushButton("حذف انتخاب‌شده‌ها"), QPushButton("خروجی JSON"), QPushButton("خروجی SQLite"),
            QPushButton("وارد کردن بانک…"), QPushButton("پاک‌سازی کامل بانک…"), QPushButton("افزودن به نادیده‌گرفته‌شده‌ها"))
        self.b_ignore.setToolTip("متن اصلیِ ردیف‌های انتخاب‌شده به «کلمات نادیده‌گرفته‌شده»ی پروفایل می‌رود و از بانک حذف می‌شود؛ "
                                 "دیگر روی صفحه تشخیص داده نمی‌شود")
        self.b_ignore.clicked.connect(self._ignore_selected)
        self.b_del.setObjectName("danger")
        self.b_reset.setObjectName("danger")
        self.b_del.clicked.connect(self._delete)
        self.b_json.clicked.connect(lambda: self._export("json"))
        self.b_sqlite.clicked.connect(lambda: self._export("sqlite"))
        self.b_import.clicked.connect(self._import)
        self.b_reset.clicked.connect(self._reset_bank)
        c.add(button_grid([self.b_ignore, self.b_del, self.b_json, self.b_sqlite, self.b_import, self.b_reset], 3))
        self.msg = label("", "muted", True)
        c.add(self.msg)
        self.body.addWidget(c)
        self._loaded.connect(self._apply)
        app.profile_changed.connect(self.reload_banks)
        self.reload_banks()

    def on_show(self) -> None:
        self.reload_banks()

    def _tm(self):
        name = self.bank.currentData()
        return self.app.service.write_tm if name == "__current__" else self.app.banks.open(name or "")

    def _bank_title(self) -> str:
        return self.bank.currentText()

    def reload_banks(self) -> None:
        keep = self.bank.currentData()
        self.bank.blockSignals(True)
        self.bank.clear()
        game = self.app.profiles.label(self.app.profiles.active())
        self.bank.addItem(f"بانک پروفایل فعال ({game})", "__current__")
        for slug in self.app.banks.list_banks():
            self.bank.addItem(("بانک عمومی" if slug == "_global" else self.app.banks.display_name(slug)), slug if slug != "_global" else "")
        self.bank.setCurrentIndex(max(0, self.bank.findData(keep if keep is not None else "__current__")))
        self.bank.blockSignals(False)
        self._reset()

    # ---- loading (off the GUI thread; shows a busy state) ------------------------------------------------------------
    def refresh(self) -> None:
        """Manual refresh (also after live translation added entries) - no need to leave the tab."""
        self._fill()

    def _reset(self) -> None:
        self.offset = 0
        self._fill()

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.loading.setText("در حال بارگذاری…" if busy else "")
        self.setCursor(Qt.CursorShape.BusyCursor if busy else Qt.CursorShape.ArrowCursor)
        self.table.setEnabled(not busy)
        for b in (self.b_prev, self.b_next, self.b_refresh, self.b_del, self.b_json, self.b_sqlite, self.b_import, self.b_reset, self.b_ignore):
            b.setEnabled(not busy)
        if not busy:
            self._update_pager()

    def _fill(self) -> None:
        self._token += 1
        token, tm, query, offset = self._token, self._tm(), self.search.text(), self.offset
        self._set_busy(True)

        def work():
            try:
                total = tm.count_matching(query)
                if offset >= total and total:                  # the last page vanished (entries deleted): go back
                    offset2 = max(0, ((total - 1) // self.PAGE) * self.PAGE)
                else:
                    offset2 = offset
                rows = tm.search(query, self.PAGE, offset2)
            except Exception:
                rows, total, offset2 = [], 0, 0
            self._loaded.emit(token, rows, total, offset2)
        threading.Thread(target=work, name="transia-tm-load", daemon=True).start()

    def _apply(self, token: int, rows, total: int, offset: int) -> None:
        if token != self._token:
            return                                              # a newer request superseded this one
        self.offset, self.total = offset, total
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for i, e in enumerate(rows):
            vals = [e.source, e.translation, e.engine, e.model, time.strftime("%Y-%m-%d %H:%M", time.localtime(e.created_at)),
                    str(e.hits), "✓" if e.manual else ""]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setData(Qt.ItemDataRole.UserRole, e.hash)
                if j not in (0, 1):                             # original text and translation can both be edited
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(i, j, it)
        self.table.blockSignals(False)
        self.count.setText(f"{self._tm().count():,} جمله")
        self._set_busy(False)

    def pages(self) -> int:
        return max(1, -(-self.total // self.PAGE))

    def _update_pager(self) -> None:
        cur = self.offset // self.PAGE + 1
        self.page_label.setText(trf("صفحه‌ی {cur} از {n}   ({total} نتیجه)", cur=cur, n=self.pages(), total=f"{self.total:,}"))
        self.b_prev.setEnabled(self.offset > 0)                         # first page: nothing before it
        self.b_next.setEnabled(self.offset + self.PAGE < self.total)    # last page: nothing after it

    def _prev(self) -> None:
        if self.offset > 0 and not self.busy:
            self.offset = max(0, self.offset - self.PAGE)
            self._fill()

    def _next(self) -> None:
        if self.offset + self.PAGE < self.total and not self.busy:
            self.offset += self.PAGE
            self._fill()

    # ---- editing / maintenance ----------------------------------------------------------------------------------------------
    def _edited(self, item) -> None:
        if item.column() == 0:
            status = self._tm().update_source(item.data(Qt.ItemDataRole.UserRole), item.text())
            self.msg.setText({"ok": "متن اصلی ویرایش شد ✓", "empty": "متن اصلی نباید خالی باشد.", "missing": "این مورد دیگر وجود ندارد.",
                              "duplicate": "این متن از قبل در بانک هست؛ تغییر اعمال نشد."}[status])
            self._fill()                                       # shows the stored value again (also reverts a refused edit)
        elif item.column() == 1:
            ok = self._tm().update_translation(item.data(Qt.ItemDataRole.UserRole), item.text())
            self.msg.setText("ویرایش ذخیره شد و دیگر توسط موتورها بازنویسی نمی‌شود ✓" if ok else "ترجمه نباید خالی باشد.")
            self._fill()

    def _delete(self) -> None:
        rows = selected_rows(self.table)
        tm = self._tm()
        for r in rows:
            tm.delete(self.table.item(r, 0).data(Qt.ItemDataRole.UserRole))
        self.msg.setText(f"{len(rows)} مورد حذف شد.")
        self._fill()

    def _owner_profile(self) -> str:
        """Which profile's ignore-list a row of the shown bank belongs to."""
        data = self.bank.currentData()
        pm = self.app.profiles
        if data == "__current__":
            return pm.active()
        if data == "":
            return ""                                          # the shared bank -> the default profile
        from ..core.profiles import slug
        return next((n for n in pm.names() if slug(n) == data), pm.active())

    def _ignore_selected(self) -> None:
        rows = selected_rows(self.table)
        if not rows:
            self.msg.setText("ابتدا یک یا چند ردیف را انتخاب کنید.")
            return
        owner = self._owner_profile()
        sources = [self.table.item(r, 0).text() for r in rows]
        hashes = {self.table.item(r, 0).text(): self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in rows}
        ok, rejected = self.app.profiles.add_ignore_phrases(sources, owner)
        tm = self._tm()
        for text in ok:
            for src, h in hashes.items():
                if " ".join(src.split()).casefold() == text.casefold():
                    tm.delete(h)                               # a mistaken detection has no place in the bank
        label_ = self.app.profiles.label(owner)
        msg = f"{len(ok)} مورد به کلمات نادیده‌گرفته‌شده‌ی «{label_}» اضافه و از بانک حذف شد."
        if rejected:
            msg += f"  {len(rejected)} مورد اضافه نشد (خالی یا بیش از {MAX_PHRASE} نویسه)."
        self.msg.setText(msg)
        self._fill()

    def _reset_bank(self) -> None:
        tm = self._tm()
        n = tm.count()
        if n == 0:
            self.msg.setText("این بانک از قبل خالی است.")
            return
        if not confirm(self, "پاک‌سازی کامل بانک ترجمه",
                       f"همه‌ی {n:,} جمله‌ی «{self._bank_title()}» برای همیشه پاک می‌شود و قابل بازگشت نیست.\n"
                       "اگر ممکن است ابتدا از بانک خروجی بگیرید.", yes_text="پاک‌سازی کامل"):
            self.msg.setText("پاک‌سازی لغو شد.")
            return
        removed = tm.clear()
        self.msg.setText(f"{removed:,} جمله پاک شد.")
        self._reset()

    def _export(self, kind: str) -> None:
        ext, flt = ("json", "JSON (*.json)") if kind == "json" else ("sqlite", "SQLite (*.sqlite)")
        path, _ = QFileDialog.getSaveFileName(self, "ذخیره‌ی بانک ترجمه", f"transia-bank.{ext}", flt)
        if not path:
            return
        tm = self._tm()
        n = tm.export_json(path) if kind == "json" else tm.export_sqlite(path)
        self.msg.setText(f"{n:,} جمله در «{Path(path).name}» ذخیره شد ✓")

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "وارد کردن بانک ترجمه", "", "بانک ترجمه (*.json *.sqlite);;همه‌ی فایل‌ها (*)")
        if not path:
            return
        try:
            st = self._tm().import_file(path)
        except TMError as exc:
            self.msg.setText(f"وارد کردن ناموفق: {exc}")
            return
        self.msg.setText(f"وارد شد ✓  جدید: {st.added}  •  به‌روز: {st.updated}  •  تکراری (رد شد): {st.skipped}  •  نامعتبر: {st.invalid}")
        self._reset()


class ShortcutsCard(Card):
    """Keyboard shortcuts, shown inside the general settings. Same behaviour as before; the layout is a strict grid
    (title | key box, status line underneath) so every row has the same size, spacing and alignment at any window width."""
    TITLES = {"toggle_live": "فعال/غیرفعال کردن ترجمه زنده", "select_region": "انتخاب محدوده‌ی ترجمه دائمی",
              "translate_once": "ترجمه یک‌باره", "toggle_overlay": "نمایش/مخفی کردن ترجمه",
              "pause": "توقف / ادامه پردازش", "open_settings": "باز کردن تنظیمات"}
    KEY_WIDTH = 200

    def __init__(self, app):
        super().__init__("میانبرها", "روی هر کادر کلیک کنید و ترکیب کلید را بزنید. تداخل‌ها و میانبرهای اشغال‌شده گزارش می‌شوند")
        self.app = app
        self.edits: dict[str, HotkeyEdit] = {}
        self.status: dict[str, QLabel] = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)
        grid.setColumnMinimumWidth(1, self.KEY_WIDTH)
        for i, (action, title) in enumerate(self.TITLES.items()):
            e = HotkeyEdit(app.settings.get(f"hotkeys.{action}", DEFAULTS["hotkeys"][action]))
            e.setFixedWidth(self.KEY_WIDTH)
            e.committed.connect(lambda _t: self._mark_dirty())
            st = label("", "muted", True)
            st.hide()
            self.edits[action], self.status[action] = e, st
            lab = label(title, wrap=True)
            grid.addWidget(lab, i * 3, 0)
            grid.addWidget(e, i * 3, 1)
            grid.addWidget(st, i * 3 + 1, 0, 1, 2)
            grid.setRowMinimumHeight(i * 3 + 2, 6)                       # the same gap after every shortcut
        self.add(grid)
        h = QHBoxLayout()
        self.apply_btn = QPushButton("ذخیره و اعمال")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.clicked.connect(self.apply)
        self.reset_btn = QPushButton("بازگردانی پیش‌فرض‌ها")
        self.reset_btn.clicked.connect(self._reset)
        h.addWidget(self.apply_btn)
        h.addWidget(self.reset_btn)
        h.addStretch(1)
        self.add(h)
        self.summary = label("", "muted", True)
        self.add(self.summary)
        app.hotkeys_applied.connect(self._show_status)

    def _set_status(self, action: str, text: str, state: str = "") -> None:
        lab = self.status[action]
        lab.setText(text)
        set_state(lab, state)
        lab.setVisible(bool(text))

    def _mark_dirty(self) -> None:
        conflicts = find_conflicts({a: e.text() for a, e in self.edits.items()})
        for a in self.status:
            if a in conflicts:
                self._set_status(a, tr("تداخل با: ") + tr("، ").join(tr(self.TITLES[o]) for o in conflicts[a]), "err")
            else:
                self._set_status(a, "")
        self.summary.setText("تغییرات هنوز اعمال نشده است." if not conflicts else "ابتدا تداخل‌ها را برطرف کنید.")
        self.apply_btn.setEnabled(not conflicts)

    def _reset(self) -> None:
        for a, e in self.edits.items():
            e.setText(DEFAULTS["hotkeys"][a])
        self._mark_dirty()

    def apply(self) -> None:
        for a, e in self.edits.items():
            try:
                self.app.settings.set(f"hotkeys.{a}", parse_hotkey(e.text()).text, save=False)
            except ValueError as exc:
                self._set_status(a, str(exc), "err")
                return
        self.app.settings.save()
        self.app.apply_hotkeys()

    def _show_status(self, st: dict) -> None:
        bad = 0
        for a in self.status:
            s = st.get(a, "")
            if s == "ok":
                self._set_status(a, "فعال ✓", "ok")
            else:
                bad += 1
                self._set_status(a, "این ترکیب توسط برنامه‌ی دیگری استفاده می‌شود؛ ترکیب دیگری انتخاب کنید." if s == "taken" else s, "err")
        self.summary.setText("همه‌ی میانبرها فعال شد ✓" if not bad else trf("{n} میانبر فعال نشد.", n=bad))


class GeneralPage(Page):
    THEME_LABELS = (("همگام با سیستم", "system"), ("روشن", "light"), ("تاریک", "dark"))

    def __init__(self, app):
        super().__init__("تنظیمات عمومی", "زبان و ظاهر برنامه، سرعت پردازش، OCR و میانبرها")
        self.app, st = app, app.settings
        # ---- interface language: always the FIRST card. Independent of the translation (source/target) languages -----------
        lc = Card("زبان رابط کاربری", "فقط زبان منوها و متن‌های برنامه را عوض می‌کند و به زبان ترجمه‌ی بازی ربطی ندارد. بدون نیاز به راه‌اندازی مجدد اعمال می‌شود.")
        self.ui_lang = QComboBox()
        for code, native in i18n.available():
            self.ui_lang.addItem(native, code)
        self.ui_lang.setCurrentIndex(max(0, self.ui_lang.findData(i18n.code)))
        self.ui_lang.currentIndexChanged.connect(self._ui_language_changed)
        lc.row("زبان", self.ui_lang)
        self.body.addWidget(lc)
        # ---- theme ----------------------------------------------------------------------------------------------------------
        tc = Card("تم برنامه", "«همگام با سیستم» تم ویندوز را دنبال می‌کند و با تغییر آن خودکار عوض می‌شود. انتخاب روشن یا تاریک ثابت می‌ماند.")
        self.theme_combo = QComboBox()
        for lab, mode in self.THEME_LABELS:
            self.theme_combo.addItem(lab, mode)
        theme = getattr(app, "theme", None)
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(theme.mode if theme else st.get("general.theme", "system"))))
        self.theme_combo.currentIndexChanged.connect(self._theme_changed)
        tc.row("تم", self.theme_combo)
        self.body.addWidget(tc)
        o = Card("OCR و سرعت")
        self.interval = self._spin(40, 1000, st.get("ocr.poll_ms", 120), "ocr.poll_ms", " ms")
        self.gap = self._spin(0, 2000, st.get("ocr.min_gap_ms", 150), "ocr.min_gap_ms", " ms")
        self.diff = self._spin(1, 20, st.get("ocr.text_diff", 3), "ocr.text_diff", " حرف")
        self.hold = self._spin(0, 5000, st.get("display.hold_ms", 700), "display.hold_ms", " ms")
        self.once = self._spin(1, 60, st.get("display.once_seconds", 6), "display.once_seconds", " ثانیه")
        self.once_auto = QCheckBox("تأیید خودکار با رها کردن ماوس (بدون Enter)")
        self.once_auto.setChecked(bool(st.get("general.once_auto_confirm", True)))
        self.once_auto.toggled.connect(lambda v: st.set("general.once_auto_confirm", bool(v)))
        o.row("سرعت بررسی تصویر (کمتر = سریع‌تر)", self.interval)
        o.row("حداقل فاصله‌ی دو OCR", self.gap)
        o.row("حساسیت تغییر متن", self.diff)
        o.row("ماندن ترجمه پس از ناپدید شدن متن", self.hold)
        self.provider = QComboBox()
        for lab, v in (("خودکار (اندازه‌گیری و انتخاب بهترین)", "auto"), ("فقط CPU", "cpu"), ("GPU — DirectML", "dml"), ("GPU — CUDA", "cuda")):
            self.provider.addItem(lab, v)
        self.provider.setCurrentIndex(max(0, self.provider.findData(st.get("ocr.provider", "auto"))))
        self.provider.currentIndexChanged.connect(self._provider_changed)
        self.ocr_info = label("", "muted", True)
        o.row("پردازنده‌ی OCR", self.provider)
        o.add(self.ocr_info)
        self.remeasure = QPushButton("اندازه‌گیری دوباره‌ی OCR")
        self.remeasure.clicked.connect(self._remeasure)
        o.add(self.remeasure)
        self.body.addWidget(o)

        oc = Card("ترجمه‌ی یک‌باره", "با میانبر، یک ناحیه را فقط یک بار ترجمه می‌کند و بعد ناپدید می‌شود.")
        oc.add(self.once_auto)
        oc.row("مدت نمایش ترجمه", self.once)
        self.body.addWidget(oc)

        self.shortcuts = ShortcutsCard(app)
        self.body.addWidget(self.shortcuts)

        w = Card("برنامه")
        self.tray = QCheckBox("با بستن پنجره، برنامه در نوار وظیفه (Tray) ادامه دهد")
        self.tray.setChecked(bool(st.get("general.minimize_to_tray", True)))
        self.tray.toggled.connect(lambda v: st.set("general.minimize_to_tray", bool(v)))
        w.add(self.tray)
        folder = QPushButton("باز کردن پوشه‌ی داده‌ها")
        folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(app.dir))))
        w.add(folder)
        w.add(label(f"{APP_NAME} {__version__}  —  " + tr("سازندگان:") + f" {AUTHORS}", "muted"))
        self.body.addWidget(w)
        uniform_controls(self)                      # every combo / number box on this page: same width and height
        self.on_show()
        app.ocr_ready.connect(lambda _: self._info())

    def _spin(self, lo, hi, val, key, suffix) -> QSpinBox:
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setValue(int(val))
        s.setSuffix(suffix)
        s.valueChanged.connect(lambda v: self.app.settings.set(key, int(v)))
        return s

    def _ui_language_changed(self) -> None:
        code = self.ui_lang.currentData()
        self.app.settings.set("general.ui_language", code)
        i18n.set_language(code)                       # MainWindow listens and re-applies text + direction instantly

    def _theme_changed(self) -> None:
        mode = self.theme_combo.currentData()
        theme = getattr(self.app, "theme", None)
        if theme is not None:
            theme.set_mode(mode)
        else:
            self.app.settings.set("general.theme", mode)

    def on_show(self) -> None:
        self._info()

    def _info(self) -> None:
        self.ocr_info.setText(self.app.ocr_summary or tr("در حال آماده‌سازی…"))

    def _provider_changed(self) -> None:
        self.app.settings.set("ocr.provider", self.provider.currentData())
        self.ocr_info.setText("برای اعمال، «اندازه‌گیری دوباره‌ی OCR» را بزنید.")

    def _remeasure(self) -> None:
        if self.app.live:
            self.ocr_info.setText("ابتدا ترجمه‌ی زنده را متوقف کنید.")
            return
        self.app.settings.set("ocr.provider_cache", {})
        self.app.ocr_engine = None
        self.app.ocr_summary = ""
        self.ocr_info.setText("در حال اندازه‌گیری… (چند ثانیه)")
        self.app.start_ocr_selection()
