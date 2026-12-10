from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QScrollArea, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from .kit import compact_combos
from .pages_a import EnginesPage, HomePage, RegionsPage
from .pages_b import AppearancePage, GeneralPage, HotkeysPage, PromptsPage, TMPage
from .pages_c import AboutPage, ProfilesPage
from .pages_tts import SpeechPage

LOGO = Path(__file__).resolve().parent.parent / "assets" / "logo.png"


class MainWindow(QMainWindow):
    NAV = [("صفحه اصلی", HomePage), ("پروفایل‌های بازی", ProfilesPage), ("موتورهای ترجمه", EnginesPage),
           ("محدوده‌های ترجمه", RegionsPage), ("بانک ترجمه", TMPage), ("ظاهر زیرنویس", AppearancePage),
           ("هوش مصنوعی و پرامپت", PromptsPage), ("میانبرها", HotkeysPage), ("تنظیمات عمومی", GeneralPage),
           ("استودیوی گفتار", SpeechPage), ("درباره‌ی برنامه", AboutPage)]

    def __init__(self, app, with_tray: bool = True):
        super().__init__()
        self.core = app
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        scr = QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr else None
        # fit the visible desktop (a laptop at 125-150% scaling is only ~1000x600 logical px)
        self.resize(min(1080, int(avail.width() * 0.92)) if avail else 1080, min(780, int(avail.height() * 0.92)) if avail else 780)
        self.setMinimumSize(640, 440)
        self._quitting = False
        icon = QIcon(str(LOGO)) if LOGO.exists() else QIcon()
        self.setWindowIcon(icon)

        side = QWidget()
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
        side.setStyleSheet("background: #0c0f15;")
        side.setFixedWidth(184)

        self.stack = QStackedWidget()
        self.pages = []
        for name, cls in self.NAV:
            page = cls(app)
            compact_combos(page)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            # the scrollbar's gutter is ALWAYS reserved (its track blends into the sidebar colour), so the text keeps the same
            # distance from the side wall whether or not the page needs scrolling
            scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
            self.pages.append(page)
            self.nav.addItem(QListWidgetItem(name))
        self.nav.currentRowChanged.connect(self._page_changed)

        central = QWidget()
        h = QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self.stack, 1)
        h.addWidget(side)
        self.setCentralWidget(central)
        self.statusBar().setStyleSheet("background: #0c0f15; color: #8892a6;")
        app.status.connect(self._status)
        self.nav.setCurrentRow(0)

        self.tray = None
        if with_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._make_tray(icon)

    def _page_changed(self, row: int) -> None:
        self.stack.setCurrentIndex(row)
        self.pages[row].on_show()

    def show_page(self, index) -> None:
        """index: row number or the page class (so callers do not depend on the menu order)."""
        if not isinstance(index, int):
            index = next(i for i, (_, cls) in enumerate(self.NAV) if cls is index)
        self.nav.setCurrentRow(index)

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
                act = QAction(text, menu)
                act.triggered.connect(lambda _=False, f=fn: f())
                menu.addAction(act)
        self._menu = menu
        self.tray.setContextMenu(menu)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(lambda r: self.bring_to_front() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()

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
