"""UI building blocks: theme, cards, labelled rows, colour/hotkey/slider controls. Persian + RTL."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import (QSizePolicy, QAbstractScrollArea, QAbstractSpinBox, QApplication, QColorDialog, QComboBox, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSlider, QVBoxLayout, QWidget)

from ..core.hotkeys import parse_hotkey

ACCENT = "#4fd1ff"
ICONS = (Path(__file__).resolve().parent.parent / "assets" / "icons").as_posix()
QSS = f"""
* {{ font-family: 'Vazirmatn'; font-size: 13px; color: #e8ecf3; }}
QMainWindow, QDialog {{ background: #11141b; }}
QWidget#page {{ background: #11141b; }}
QScrollArea {{ background: #11141b; border: none; }}
QScrollArea > QWidget > QWidget {{ background: #11141b; }}
QListWidget#nav {{ background: #0c0f15; border: none; padding: 8px; outline: 0; min-width: 168px; max-width: 168px; }}
QListWidget#nav::item {{ padding: 8px 12px; border-radius: 9px; margin: 1px 0; color: #aab3c5; }}
QListWidget#nav::item:selected {{ background: #1b2331; color: {ACCENT}; }}
QListWidget#nav::item:hover {{ background: #161c28; }}
QFrame#card {{ background: #181d28; border: 1px solid #232b3b; border-radius: 12px; }}
QLabel#h1 {{ font-size: 20px; font-weight: 700; }}
QLabel#h2 {{ font-size: 14px; font-weight: 700; color: {ACCENT}; }}
QLabel#muted {{ color: #8892a6; }}
QLabel#warn {{ color: #ffc266; }}
QPushButton {{ background: #222b3d; border: 1px solid #2c374d; border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ background: #2a3550; }}
QPushButton:disabled {{ color: #5d667a; background: #1a2030; }}
QPushButton#primary {{ background: {ACCENT}; color: #04202b; border: none; font-weight: 700; padding: 10px 22px; }}
QPushButton#primary:hover {{ background: #7ddfff; }}
QPushButton#danger {{ background: #3a1e26; border-color: #5a2a36; }}
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTableWidget, QListWidget#plain {{
    background: #0f131b; border: 1px solid #2a3347; border-radius: 8px; padding: 6px 8px; selection-background-color: #25456a; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: #0f131b; border: 1px solid #2a3347; selection-background-color: #25456a; }}
QHeaderView::section {{ background: #141926; border: none; padding: 6px; color: #aab3c5; }}
QTableWidget {{ gridline-color: #1d2433; }}
QSpinBox, QDoubleSpinBox {{ padding-left: 34px; padding-right: 34px; min-height: 22px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: center right; width: 30px; height: 28px;
    background: #222b3d; border: 1px solid #2c374d; border-radius: 6px; margin: 2px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: center left; width: 30px; height: 28px;
    background: #222b3d; border: 1px solid #2c374d; border-radius: 6px; margin: 2px; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: #2a3550; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({ICONS}/plus.png); width: 14px; height: 14px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({ICONS}/minus.png); width: 14px; height: 14px; }}
QSpinBox::up-arrow:hover, QDoubleSpinBox::up-arrow:hover {{ image: url({ICONS}/plus-hover.png); }}
QSpinBox::down-arrow:hover, QDoubleSpinBox::down-arrow:hover {{ image: url({ICONS}/minus-hover.png); }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center left; width: 30px; border: none; }}
QComboBox::down-arrow {{ image: url({ICONS}/chevron-down.png); width: 14px; height: 14px; }}
QSlider::groove:horizontal {{ height: 5px; background: #2a3347; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 16px; margin: -6px 0; border-radius: 8px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid #3a4560; background: #0f131b; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QScrollBar:vertical {{ background: #0c0f15; width: 13px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #4a5775; border-radius: 5px; min-height: 36px; margin: 2px; }}
QScrollBar::handle:vertical:disabled {{ background: transparent; }}
QScrollBar::handle:vertical:hover {{ background: {ACCENT}; }}
QScrollBar:horizontal {{ background: #0c0f15; height: 13px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #4a5775; border-radius: 5px; min-width: 36px; margin: 2px; }}
QScrollBar::handle:horizontal:hover {{ background: {ACCENT}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""


RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignAbsolute


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    """Persian UI: text hugs the RIGHT edge whatever its script (Latin text would otherwise sit on the left)."""
    l = QLabel(text)
    l.setAlignment(RIGHT)
    if name:
        l.setObjectName(name)
    l.setWordWrap(wrap)
    return l


class Card(QFrame):
    def __init__(self, title: str = "", hint: str = ""):
        super().__init__()
        self.setObjectName("card")
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(18, 14, 18, 16)
        self.v.setSpacing(10)
        if title:
            self.v.addWidget(label(title, "h2"))
        if hint:
            self.v.addWidget(label(hint, "muted", True))

    def add(self, w) -> None:
        self.v.addWidget(w) if isinstance(w, QWidget) else self.v.addLayout(w)

    def row(self, text: str, *widgets, stretch_last: bool = True) -> QHBoxLayout:
        h = QHBoxLayout()
        h.setSpacing(10)
        lab = QLabel(text)
        lab.setAlignment(RIGHT)
        lab.setMinimumWidth(140)
        h.addWidget(lab)
        for i, w in enumerate(widgets):
            if isinstance(w, QLabel):
                w.setAlignment(RIGHT)
            h.addWidget(w, 1 if (stretch_last and i == len(widgets) - 1) else 0)
        self.v.addLayout(h)
        return h


class Page(QWidget):
    """A scrollable-free page with a title; subclasses add Cards to ``self.body``."""

    def __init__(self, title: str, subtitle: str = ""):
        super().__init__()
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 18)
        outer.setSpacing(12)
        outer.addWidget(label(title, "h1"))
        if subtitle:
            outer.addWidget(label(subtitle, "muted", True))
        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        outer.addLayout(self.body)
        outer.addStretch(1)

    def on_show(self) -> None:           # called when the page becomes visible: refresh dynamic content
        pass


class ColorButton(QPushButton):
    changed = Signal(str)

    def __init__(self, color: str = "#ffffff"):
        super().__init__()
        self._c = color
        self.setFixedWidth(84)
        self.clicked.connect(self._pick)
        self._paint()

    def color(self) -> str:
        return self._c

    def set_color(self, c: str) -> None:
        if QColor(c).isValid():
            self._c = QColor(c).name()
            self._paint()

    def _paint(self) -> None:
        fg = "#000" if QColor(self._c).lightness() > 140 else "#fff"
        self.setText("\u202a" + self._c.upper() + "\u202c")      # LTR embedding: '#FFFFFF' must not be mirrored in RTL
        self.setStyleSheet(f"QPushButton {{ background: {self._c}; color: {fg}; border: 1px solid #555; }}")

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self._c), self, "انتخاب رنگ")
        if c.isValid():
            self.set_color(c.name())
            self.changed.emit(self._c)


class LabeledSlider(QWidget):
    changed = Signal(float)

    def __init__(self, lo: float, hi: float, step: float = 1.0, value: float = 0.0, fmt: str = "{:g}"):
        super().__init__()
        self.lo, self.step, self.fmt = lo, step, fmt
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        self.s = QSlider(Qt.Orientation.Horizontal)
        self.s.setRange(0, int(round((hi - lo) / step)))
        self.val = QLabel()
        self.val.setMinimumWidth(48)
        h.addWidget(self.s, 1)
        h.addWidget(self.val)
        self.set_value(value)
        self.s.valueChanged.connect(self._moved)

    def value(self) -> float:
        return round(self.lo + self.s.value() * self.step, 6)

    def set_value(self, v: float) -> None:
        self.s.blockSignals(True)
        self.s.setValue(int(round((float(v) - self.lo) / self.step)))
        self.s.blockSignals(False)
        self.val.setText(self.fmt.format(self.value()))

    def _moved(self) -> None:
        self.val.setText(self.fmt.format(self.value()))
        self.changed.emit(self.value())


_KEY_NAMES = {Qt.Key.Key_Space: "Space", Qt.Key.Key_Return: "Enter", Qt.Key.Key_Enter: "Enter", Qt.Key.Key_Tab: "Tab",
              Qt.Key.Key_Insert: "Insert", Qt.Key.Key_Delete: "Delete", Qt.Key.Key_Home: "Home", Qt.Key.Key_End: "End",
              Qt.Key.Key_PageUp: "PageUp", Qt.Key.Key_PageDown: "PageDown", Qt.Key.Key_Left: "Left", Qt.Key.Key_Right: "Right",
              Qt.Key.Key_Up: "Up", Qt.Key.Key_Down: "Down", Qt.Key.Key_Pause: "Pause", Qt.Key.Key_Escape: "Esc",
              Qt.Key.Key_Backspace: "Backspace"}


def key_event_to_text(e: QKeyEvent) -> str | None:
    """Qt key event -> 'Ctrl+Alt+T' (None while only modifiers are held / unsupported key)."""
    k = e.key()
    if k in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_unknown):
        return None
    mods = e.modifiers()
    parts = []
    for flag, name in ((Qt.KeyboardModifier.ControlModifier, "Ctrl"), (Qt.KeyboardModifier.AltModifier, "Alt"),
                       (Qt.KeyboardModifier.ShiftModifier, "Shift"), (Qt.KeyboardModifier.MetaModifier, "Win")):
        if mods & flag:
            parts.append(name)
    if Qt.Key.Key_F1 <= k <= Qt.Key.Key_F24:
        key = f"F{k - Qt.Key.Key_F1 + 1}"
    elif Qt.Key.Key_A <= k <= Qt.Key.Key_Z or Qt.Key.Key_0 <= k <= Qt.Key.Key_9:
        key = chr(k)
    elif k in _KEY_NAMES:
        key = _KEY_NAMES[k]
    elif 0x20 < k < 0x7F:
        key = chr(k)
    else:
        return None
    return "+".join(parts + [key])


class HotkeyEdit(QLineEdit):
    """Click, then press the combination. Esc clears the capture; invalid combos are refused with a hint."""
    committed = Signal(str)

    def __init__(self, text: str = ""):
        super().__init__(text)
        self.setReadOnly(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setPlaceholderText("کلیک کنید و کلیدها را بزنید")
        self.setMinimumWidth(150)

    def keyPressEvent(self, e: QKeyEvent) -> None:
        txt = key_event_to_text(e)
        if txt is None:
            return
        try:
            parse_hotkey(txt)
        except ValueError as exc:
            self.setToolTip(str(exc))
            self.setStyleSheet("border-color: #ff7b7b;")
            return
        self.setStyleSheet("")
        self.setToolTip("")
        self.setText(txt)
        self.committed.emit(txt)


def selected_row(table) -> int:
    """Row the user means: the current cell's row, else the first selected row, else -1."""
    row = table.currentRow()
    if row >= 0:
        return row
    sel = table.selectionModel().selectedRows() if table.selectionModel() else []
    return sel[0].row() if sel else -1


def selected_rows(table) -> list[int]:
    rows = {i.row() for i in table.selectedItems()}
    if not rows and table.currentRow() >= 0:
        rows = {table.currentRow()}
    return sorted(rows)


def button_grid(buttons: list, cols: int = 3):
    """Buttons that WRAP onto several rows instead of forcing the window to be wide."""
    from PySide6.QtWidgets import QGridLayout
    g = QGridLayout()
    g.setHorizontalSpacing(8)
    g.setVerticalSpacing(8)
    for i, b in enumerate(buttons):
        g.addWidget(b, i // cols, i % cols)
    for c in range(cols):
        g.setColumnStretch(c, 1)
    return g


def compact_combos(root: QWidget) -> None:
    """Combo boxes must not demand the width of their longest entry."""
    from PySide6.QtWidgets import QComboBox
    for c in root.findChildren(QComboBox):
        c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        c.setMinimumContentsLength(10)
        c.setMinimumWidth(120)                      # editable combos otherwise take the width of their placeholder text


class PreviewLabel(QLabel):
    """Shows a pixmap scaled to the available width (keeps aspect), never forcing the page wider."""

    def __init__(self):
        super().__init__()
        self._pm = None
        self.setMinimumWidth(160)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def set_source(self, pm) -> None:
        self._pm = pm
        self._apply()

    def pixmap_source(self):
        return self._pm

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._apply()

    def _apply(self) -> None:
        if self._pm is not None and self.width() > 20:
            scaled = self._pm.scaledToWidth(min(self.width(), self._pm.width()), Qt.TransformationMode.SmoothTransformation)
            self.setFixedHeight(scaled.height())
            super().setPixmap(scaled)


class WheelGuard(QObject):
    """Mouse-wheel must only SCROLL THE PAGE. Combo boxes, spin boxes and sliders never change value from the wheel
    (they still change with clicks, drags and the keyboard when focused)."""

    def eventFilter(self, obj, ev) -> bool:
        if ev.type() == QEvent.Type.Wheel and isinstance(obj, (QComboBox, QAbstractSpinBox, QSlider)):
            area = obj.parentWidget()
            while area is not None and not isinstance(area, QAbstractScrollArea):
                area = area.parentWidget()
            if area is not None:
                QApplication.sendEvent(area.viewport(), ev)            # hand the wheel to the page
            ev.accept()
            return True
        return False


_guard: WheelGuard | None = None


def install_wheel_guard(app: QApplication) -> WheelGuard:
    global _guard
    if _guard is None:
        _guard = WheelGuard(app)
        app.installEventFilter(_guard)
    return _guard


# ---- confirmation dialogs (module-level so tests can replace them) -------------------------------------------------------
def confirm(parent, title: str, text: str, yes_text: str = "بله", no_text: str = "انصراف", danger: bool = True) -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question)
    box.setWindowTitle(title)
    box.setText(text)
    box.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    yes = box.addButton(yes_text, QMessageBox.ButtonRole.DestructiveRole if danger else QMessageBox.ButtonRole.AcceptRole)
    no = box.addButton(no_text, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(no)                                     # Enter never confirms a destructive action
    box.exec()
    return box.clickedButton() is yes


def choose(parent, title: str, text: str, options: list[str], cancel_text: str = "انصراف") -> int | None:
    """Several actions + cancel. Returns the index of the chosen option or None."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(title)
    box.setText(text)
    box.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    btns = [box.addButton(o, QMessageBox.ButtonRole.DestructiveRole) for o in options]
    cancel = box.addButton(cancel_text, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    return btns.index(clicked) if clicked in btns else None


def side_button(btn: QPushButton) -> QPushButton:
    """A small action button next to a field: keeps its natural width so the field gets the space."""
    btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return btn


def wide_field(w: QWidget) -> QWidget:
    w.setSizePolicy(QSizePolicy.Policy.Expanding, w.sizePolicy().verticalPolicy())
    return w
