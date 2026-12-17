"""Central theme system: brand colours, Light / Dark palettes, the style sheet built from them and the System/Light/Dark manager.

* ``BRAND`` holds the four identity colours. Light mode uses them as they are; Dark mode uses darker relatives of the SAME hues
  (warm sand sidebar, warm charcoal content, mint accent), so Transia stays recognisable in both.
* Every colour in the UI comes from a ``Palette``. Pages never hard-code colours: they set a dynamic ``state`` property
  (``ok`` / ``warn`` / ``err``) on a widget and the style sheet colours it for the active theme (see ``set_state``).
* To change the look, edit ``BRAND`` / ``LIGHT`` / ``DARK`` here; nothing else needs to change.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal

ASSETS_ICONS = Path(__file__).resolve().parent.parent / "assets" / "icons"
MODES = ("system", "light", "dark")
BRAND = {"menu": "#FFD9AC", "surface": "#FFFFF0", "mint": "#92FFD4", "sand": "#FFE7B0"}


@dataclass(frozen=True)
class Palette:
    name: str
    bg: str                 # page / content area
    card: str
    card_border: str
    sidebar: str            # left menu
    nav_fg: str
    nav_hover: str
    nav_sel_bg: str
    nav_sel_fg: str
    text: str
    muted: str
    accent: str             # accent used for headings, focus rings, slider
    accent_fill: str        # filled primary buttons / checked boxes
    accent_fill_hover: str
    on_accent: str          # text on accent_fill
    input_bg: str
    input_border: str
    selection: str
    btn_bg: str
    btn_border: str
    btn_hover: str
    btn_dis_bg: str
    btn_dis_fg: str
    danger_bg: str
    danger_border: str
    scroll_handle: str
    ok: str
    warn: str
    err: str
    tip_bg: str
    tip_fg: str
    round_bg: str           # the round sidebar buttons
    round_hover: str
    icons: str              # folder of spin/combo arrows for this theme


LIGHT = Palette(
    name="light", bg=BRAND["surface"], card="#FFFFFF", card_border="#EAD9B4", sidebar=BRAND["menu"],
    nav_fg="#4A3A22", nav_hover="#FFE7B0", nav_sel_bg="#FFFFF0", nav_sel_fg="#0B5A40",
    text="#2A2118", muted="#6B5F4D", accent="#0E7A57", accent_fill=BRAND["mint"], accent_fill_hover="#B4FFE3", on_accent="#0F2A20",
    input_bg="#FFFFFF", input_border="#D9C79B", selection=BRAND["sand"],
    btn_bg=BRAND["sand"], btn_border="#E3CD93", btn_hover="#FFDD8F", btn_dis_bg="#F3EBD2", btn_dis_fg="#A09680",
    danger_bg="#FFE1DC", danger_border="#E8A9A0", scroll_handle="#D3B98A",
    ok="#12724B", warn="#8F5200", err="#B3261E", tip_bg="#FFF7DA", tip_fg="#2A2118",
    round_bg="#FFF2D8", round_hover=BRAND["mint"], icons=(ASSETS_ICONS / "light").as_posix())

DARK = Palette(
    # Match the original Transia Main dark palette (cool charcoal + cyan), while keeping the
    # dynamic palette system introduced in 0.3.0.
    name="dark", bg="#11141b", card="#181d28", card_border="#232b3b", sidebar="#0c0f15",
    nav_fg="#aab3c5", nav_hover="#161c28", nav_sel_bg="#1b2331", nav_sel_fg="#4fd1ff",
    text="#e8ecf3", muted="#8892a6", accent="#4fd1ff", accent_fill="#4fd1ff", accent_fill_hover="#7ddfff", on_accent="#04202b",
    input_bg="#0f131b", input_border="#2a3347", selection="#25456a",
    btn_bg="#222b3d", btn_border="#2c374d", btn_hover="#2a3550", btn_dis_bg="#1a2030", btn_dis_fg="#5d667a",
    danger_bg="#3a1e26", danger_border="#5a2a36", scroll_handle="#4a5775",
    ok="#7ee8a6", warn="#ffc266", err="#ff8a8a", tip_bg="#0f131b", tip_fg="#e8ecf3",
    round_bg="#222b3d", round_hover="#2a3550", icons=ASSETS_ICONS.as_posix())


PALETTES = {"light": LIGHT, "dark": DARK}


def build_qss(p: Palette) -> str:
    return f"""
* {{ font-family: 'Vazirmatn'; font-size: 13px; color: {p.text}; }}
QMainWindow, QDialog {{ background: {p.bg}; }}
QMessageBox {{ background: {p.bg}; }}
QWidget#page {{ background: {p.bg}; }}
QWidget#side {{ background: {p.sidebar}; }}
QScrollArea {{ background: {p.bg}; border: none; }}
QScrollArea > QWidget > QWidget {{ background: {p.bg}; }}
QStatusBar {{ background: {p.sidebar}; color: {p.nav_fg}; }}
QToolTip {{ background: {p.tip_bg}; color: {p.tip_fg}; border: 1px solid {p.card_border}; padding: 5px 8px; }}
QMenu {{ background: {p.card}; border: 1px solid {p.card_border}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {p.selection}; }}
QMenu::separator {{ height: 1px; background: {p.card_border}; margin: 4px 8px; }}
QListWidget#nav {{ background: {p.sidebar}; border: none; padding: 8px; outline: 0; min-width: 168px; max-width: 168px; }}
QListWidget#nav::item {{ padding: 8px 12px; border-radius: 9px; margin: 1px 0; color: {p.nav_fg}; }}
QListWidget#nav::item:selected {{ background: {p.nav_sel_bg}; color: {p.nav_sel_fg}; }}
QListWidget#nav::item:hover {{ background: {p.nav_hover}; }}
QPushButton#round {{ background: {p.round_bg}; border: 1px solid {p.card_border}; border-radius: 19px; padding: 0; min-width: 38px; max-width: 38px; min-height: 38px; max-height: 38px; }}
QPushButton#round:hover {{ background: {p.round_hover}; }}
QPushButton#round:checked {{ background: {p.nav_sel_bg}; border-color: {p.accent}; }}
QFrame#card {{ background: {p.card}; border: 1px solid {p.card_border}; border-radius: 12px; }}
QLabel {{ background: transparent; }}
QLabel#h1 {{ font-size: 20px; font-weight: 700; }}
QLabel#h2 {{ font-size: 14px; font-weight: 700; color: {p.accent}; }}
QLabel#muted {{ color: {p.muted}; }}
QLabel#warn {{ color: {p.warn}; }}
QLabel[state="ok"] {{ color: {p.ok}; }}
QLabel[state="warn"] {{ color: {p.warn}; }}
QLabel[state="err"] {{ color: {p.err}; }}
QPushButton {{ background: {p.btn_bg}; border: 1px solid {p.btn_border}; border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ background: {p.btn_hover}; }}
QPushButton:disabled {{ color: {p.btn_dis_fg}; background: {p.btn_dis_bg}; }}
QPushButton#primary {{ background: {p.accent_fill}; color: {p.on_accent}; border: none; font-weight: 700; padding: 10px 22px; }}
QPushButton#primary:hover {{ background: {p.accent_fill_hover}; }}
QPushButton#primary:disabled {{ background: {p.btn_dis_bg}; color: {p.btn_dis_fg}; }}
QPushButton#danger {{ background: {p.danger_bg}; border-color: {p.danger_border}; }}
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTableWidget, QListWidget#plain {{
    background: {p.input_bg}; border: 1px solid {p.input_border}; border-radius: 8px; padding: 6px 8px; selection-background-color: {p.selection}; selection-color: {p.text}; }}
QLineEdit[state="err"] {{ border-color: {p.err}; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-color: {p.accent}; }}
QComboBox QAbstractItemView {{ background: {p.input_bg}; border: 1px solid {p.input_border}; selection-background-color: {p.selection}; selection-color: {p.text}; }}
QComboBox QAbstractItemView:disabled, QComboBox::item:disabled {{ color: {p.btn_dis_fg}; }}
QHeaderView::section {{ background: {p.btn_dis_bg}; border: none; padding: 6px; color: {p.muted}; }}
QTableWidget {{ gridline-color: {p.card_border}; alternate-background-color: {p.bg}; }}
QSpinBox, QDoubleSpinBox {{ padding-left: 34px; padding-right: 34px; min-height: 22px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: center right; width: 30px; height: 28px;
    background: {p.btn_bg}; border: 1px solid {p.btn_border}; border-radius: 6px; margin: 2px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: center left; width: 30px; height: 28px;
    background: {p.btn_bg}; border: 1px solid {p.btn_border}; border-radius: 6px; margin: 2px; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {p.btn_hover}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({p.icons}/plus.png); width: 14px; height: 14px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({p.icons}/minus.png); width: 14px; height: 14px; }}
QSpinBox::up-arrow:hover, QDoubleSpinBox::up-arrow:hover {{ image: url({p.icons}/plus-hover.png); }}
QSpinBox::down-arrow:hover, QDoubleSpinBox::down-arrow:hover {{ image: url({p.icons}/minus-hover.png); }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center left; width: 30px; border: none; }}
QComboBox::down-arrow {{ image: url({p.icons}/chevron-down.png); width: 14px; height: 14px; }}
QSlider::groove:horizontal {{ height: 5px; background: {p.input_border}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {p.accent}; width: 16px; margin: -6px 0; border-radius: 8px; }}
QSlider::sub-page:horizontal {{ background: {p.accent}; border-radius: 2px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid {p.input_border}; background: {p.input_bg}; }}
QCheckBox::indicator:checked {{ background: {p.accent_fill}; border-color: {p.accent}; }}
QScrollBar:vertical {{ background: {p.sidebar}; width: 13px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {p.scroll_handle}; border-radius: 5px; min-height: 36px; margin: 2px; }}
QScrollBar::handle:vertical:disabled {{ background: transparent; }}
QScrollBar::handle:vertical:hover {{ background: {p.accent}; }}
QScrollBar:horizontal {{ background: {p.sidebar}; height: 13px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {p.scroll_handle}; border-radius: 5px; min-width: 36px; margin: 2px; }}
QScrollBar::handle:horizontal:hover {{ background: {p.accent}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""


def system_scheme() -> str:
    """'dark' or 'light' as reported by the operating system (light when Qt cannot tell)."""
    from PySide6.QtGui import QGuiApplication
    try:
        hints = QGuiApplication.styleHints()
        return "dark" if hints.colorScheme() == Qt.ColorScheme.Dark else "light"
    except Exception:
        return "light"


def set_state(widget, state: str = "") -> None:
    """Colour a label/field by meaning ('ok', 'warn', 'err' or '' to clear) - works in every theme."""
    if (widget.property("state") or "") == state:
        return
    widget.setProperty("state", state or None)
    st = widget.style()
    st.unpolish(widget)
    st.polish(widget)


class ThemeManager(QObject):
    """System / Light / Dark. 'system' follows the OS live; an explicit choice wins over later OS changes. Saved in settings."""
    changed = Signal(str)                 # effective palette name

    KEY = "general.theme"

    def __init__(self, app, settings):
        super().__init__()
        self.app, self.settings = app, settings
        mode = settings.get(self.KEY, "system")
        self._mode = mode if mode in MODES else "system"
        self._effective = ""
        try:
            from PySide6.QtGui import QGuiApplication
            QGuiApplication.styleHints().colorSchemeChanged.connect(self._os_changed)
        except Exception:
            pass

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def effective(self) -> str:
        return system_scheme() if self._mode == "system" else self._mode

    @property
    def palette(self) -> Palette:
        return PALETTES[self.effective]

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            return
        self._mode = mode
        self.settings.set(self.KEY, mode)
        self.apply(force=True)

    def _os_changed(self, *_):
        if self._mode == "system":
            self.apply()

    def apply(self, force: bool = False) -> None:
        eff = self.effective
        if eff == self._effective and not force:
            return
        self._effective = eff
        qss = build_qss(PALETTES[eff])
        if self.app.styleSheet() != qss:                  # re-styling every live widget is the expensive part: only when it changes
            self.app.setStyleSheet(qss)
        self.changed.emit(eff)
