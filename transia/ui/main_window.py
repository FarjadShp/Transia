from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QBoxLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMenu, QPushButton,
                               QScrollArea, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from ..i18n import i18n, retranslate, tr
from .kit import compact_combos, realign, round_icon
from .pages_a import EnginesPage, HomePage, RegionsPage
from .pages_b import AppearancePage, GeneralPage, PromptsPage, TMPage
from .theme import ThemeManager
from .pages_c import AboutPage, ProfilesPage
from .pages_tts import SpeechPage

LOGO = Path(__file__).resolve().parent.parent / "assets" / "logo.png"


class MainWindow(QMainWindow):
    # main menu (the list in the sidebar) ...
    NAV = [("صفحه اصلی", HomePage), ("پروفایل‌های بازی", ProfilesPage), ("موتورهای ترجمه", EnginesPage),
           ("محدوده‌های ترجمه", RegionsPage), ("بانک ترجمه", TMPage), ("ظاهر زیرنویس", AppearancePage),
           ("هوش مصنوعی و پرامپت", PromptsPage), ("استودیوی گفتار", SpeechPage)]
    # ... and the two pages reached by the round buttons fixed at the bottom of the same sidebar: (tooltip, page, icon)
    FOOTER = [("تنظیمات عمومی", GeneralPage, "gear"), ("درباره‌ی برنامه", AboutPage, "help")]

    def __init__(self, app, with_tray: bool = True):
        super().__init__()
        self.core = app
        if getattr(app, "theme", None) is None:
            app.theme = ThemeManager(QApplication.instance(), app.settings)
        i18n.set_language(app.settings.get("general.ui_language", "en"), emit=False)
        QApplication.instance().setLayoutDirection(i18n.layout_direction())
        app.theme.apply()                      # style sheet BEFORE the pages exist: re-styling a finished window is slow
        self.tray = None
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setLayoutDirection(i18n.layout_direction())
        scr = QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr else None
        # fit the visible desktop (a laptop at 125-150% scaling is only ~1000x600 logical px)
        self.resize(min(1080, int(avail.width() * 0.92)) if avail else 1080, min(780, int(avail.height() * 0.92)) if avail else 780)
        self.setMinimumSize(640, 440)
        self._quitting = False
        icon = QIcon(str(LOGO)) if LOGO.exists() else QIcon()
        self.setWindowIcon(icon)

        side = QWidget()
        side.setLayoutDirection(i18n.layout_direction())  # RTL contents, without moving the sidebar to the right
        side.setObjectName("side")
        self.side = side
        sv = QVBoxLayout(side)
        sv.setContentsMargins(8, 10, 8, 8)
        logo = QLabel()
        if LOGO.exists():
            logo.setPixmap(QPixmap(str(LOGO)).scaled(60, 60, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel(APP_NAME)
        title.setObjectName("h1")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sv.addWidget(logo)
        sv.addWidget(title)
        sv.addWidget(self.nav, 1)
        # bottom of the menu: two round buttons, pinned (never scroll, never overlap the list); left-to-right whatever the language
        foot = QWidget()
        foot.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        fh = QHBoxLayout(foot)
        fh.setContentsMargins(8, 6, 8, 4)
        fh.setSpacing(10)
        self.footer_buttons: dict[type, QPushButton] = {}
        self._footer_icons: list[tuple[QPushButton, str]] = []
        for tip, cls, kind in self.FOOTER:
            b = QPushButton()
            b.setObjectName("round")
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            b.clicked.connect(lambda _=False, c=cls: self.show_page(c))
            self.footer_buttons[cls] = b
            self._footer_icons.append((b, kind))
            fh.addWidget(b)
        fh.addStretch(1)
        sv.addWidget(foot)
        side.setFixedWidth(184)

        self.stack = QStackedWidget()
        self.stack.setLayoutDirection(i18n.layout_direction())
        self.pages = []
        for name, cls in [*self.NAV, *[(t, c) for t, c, _ in self.FOOTER]]:
            page = cls(app)
            compact_combos(page)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            # Keep the scrollbar on the LEFT in both Persian and English. The page itself
            # retains the actual language direction, so only the scroll gutter is mirrored.
            scroll.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            page.setLayoutDirection(i18n.layout_direction())
            # the scrollbar's gutter is ALWAYS reserved (its track blends into the sidebar colour), so the text keeps the same
            # distance from the side wall whether or not the page needs scrolling
            scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
            self.pages.append(page)
            if cls in dict((c, n) for n, c in self.NAV):
                self.nav.addItem(QListWidgetItem(name))
        self.nav.currentRowChanged.connect(self._nav_changed)

        central = QWidget()
        # The shell is always LTR so the sidebar stays on the left; each child keeps the selected UI direction.
        central.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._central = central
        h = QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.setDirection(QBoxLayout.Direction.LeftToRight)
        h.addWidget(side)
        h.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        app.status.connect(self._status)
        self.nav.setCurrentRow(0)
        i18n.changed.connect(lambda _c: self.apply_language())
        app.theme.changed.connect(lambda _e: self._paint_footer_icons())
        self.apply_language()

        if with_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._make_tray(icon)

    def _nav_changed(self, row: int) -> None:
        if row < 0:
            return
        self._show_index(row)

    def _show_index(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        page = self.pages[index]
        retranslate(page)                      # catches text created after the last language switch (tables, combos...)
        page.on_show()
        in_menu = index < self.nav.count()
        for cls, b in self.footer_buttons.items():
            b.setChecked(isinstance(page, cls))
        if not in_menu:
            self.nav.blockSignals(True)
            self.nav.clearSelection()
            self.nav.setCurrentRow(-1)
            self.nav.blockSignals(False)

    def show_page(self, index) -> None:
        """index: position in ``self.pages`` or the page class (so callers do not depend on the menu order)."""
        if not isinstance(index, int):
            index = next(i for i, p in enumerate(self.pages) if isinstance(p, index))
        if index < self.nav.count():
            if self.nav.currentRow() == index:
                self._show_index(index)
            else:
                self.nav.setCurrentRow(index)
        else:
            self._show_index(index)

    def _paint_footer_icons(self) -> None:
        color = self.core.theme.palette.nav_fg
        for b, kind in self._footer_icons:
            b.setIcon(round_icon(kind, color, 22))
            b.setIconSize(b.iconSize().__class__(22, 22))

    def apply_language(self) -> None:
        """Instant UI language switch: direction, text, alignment. Nothing is re-created and no OCR/translation work is restarted."""
        d = i18n.layout_direction()
        QApplication.instance().setLayoutDirection(d)
        self.setLayoutDirection(d)
        self.side.setLayoutDirection(d)       # Persian labels stay RTL while the sidebar remains physically left
        self.stack.setLayoutDirection(d)
        for i in range(self.stack.count()):
            scroll = self.stack.widget(i)
            # Scrollbar remains physically LEFT regardless of the selected UI language.
            scroll.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            if scroll.widget() is not None:
                scroll.widget().setLayoutDirection(d)
        retranslate(self)
        realign(self)
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        if self.tray is not None:
            self._make_tray_menu_texts()
        self._paint_footer_icons()
        for b in self.footer_buttons.values():
            b.setAccessibleName(b.toolTip())

    def page(self, cls):
        return next(p for p in self.pages if isinstance(p, cls))

    def _status(self, msg: str) -> None:
        if msg == "open_settings":
            self.bring_to_front()
        else:
            self.statusBar().showMessage(msg, 6000)

    def bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ---- tray ---------------------------------------------------------------------------------------
    def _make_tray(self, icon: QIcon) -> None:
        self.tray = QSystemTrayIcon(icon, self)
        menu = QMenu()
        for text, fn in (("نمایش پنجره", self.bring_to_front), ("شروع / توقف ترجمه زنده", self.core.toggle_live),
                         ("نمایش / پنهان‌کردن ترجمه", lambda: self.core.handle_action("toggle_overlay")), (None, None),
                         ("خروج", self.quit_app)):
            if text is None:
                menu.addSeparator()
            else:
                act = QAction(tr(text), menu)
                act.setData(text)                                  # source text, so the menu can follow the UI language
                act.triggered.connect(lambda _=False, f=fn: f())
                menu.addAction(act)
        self._menu = menu
        self.tray.setContextMenu(menu)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(lambda r: self.bring_to_front() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()

    def _make_tray_menu_texts(self) -> None:
        for act in self._menu.actions():
            if act.data():
                act.setText(tr(str(act.data())))

    def closeEvent(self, e) -> None:
        if not self._quitting and self.tray is not None and self.core.settings.get("general.minimize_to_tray", True):
            e.ignore()
            self.hide()
            self.tray.showMessage(APP_NAME, "برنامه در نوار وظیفه ادامه می‌دهد. برای خروج از منوی آیکن استفاده کنید.",
                                  QSystemTrayIcon.MessageIcon.Information, 3000)
            return
        self._quitting = True
        self.core.shutdown()
        e.accept()
        QApplication.quit()

    def quit_app(self) -> None:
        self._quitting = True
        self.close()
