"""python -m transia"""
from __future__ import annotations

import faulthandler
import logging
import logging.handlers
import sys
import traceback

from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME
from .core.paths import data_dir


def _setup_logging(d) -> None:
    handler = logging.handlers.RotatingFileHandler(d / "transia.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    try:
        faulthandler.enable(open(d / "crash.log", "a"))
    except Exception:
        pass

    def hook(et, ev, tb):
        logging.getLogger("transia").critical("Unhandled exception", exc_info=(et, ev, tb))
        sys.__excepthook__(et, ev, tb)
    sys.excepthook = hook


def main() -> int:
    d = data_dir()
    _setup_logging(d)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    from .i18n import install_shims
    install_shims()                                   # constant UI text follows the UI language (see i18n/__init__.py)

    lock = QLockFile(str(d / "transia.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(200):
        QMessageBox.information(None, APP_NAME, "Transia is already running (look for its icon in the taskbar).  |  Transia از قبل در حال اجراست.")
        return 0

    from .overlay.render import load_fonts
    from .ui.kit import install_wheel_guard
    from .ui.main_window import LOGO, MainWindow
    load_fonts()
    app.setFont(QFont("Vazirmatn", 10))
    # the style sheet comes from ThemeManager (System / Light / Dark), which MainWindow creates and applies
    install_wheel_guard(app)
    if LOGO.exists():
        app.setWindowIcon(QIcon(str(LOGO)))

    from .app import TransiaApp
    core = TransiaApp(d)
    app.aboutToQuit.connect(core.shutdown)
    core.start_ocr_selection()
    win = MainWindow(core)
    win.show()
    core.updates.finished.connect(lambda r: core.status.emit(r.message) if r.status == "available" else None)
    core.updates.maybe_auto_check()              # only if the user enabled it (default: off)
    try:
        return app.exec()
    except Exception:
        traceback.print_exc()
        return 1
    finally:
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
