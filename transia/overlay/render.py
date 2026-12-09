"""Subtitle rendering: Persian RTL text with coloured speaker name, outline and background.

Pure QPainter/QTextDocument -> QImage, no windows involved, so every appearance option can
be verified headlessly (``QT_QPA_PLATFORM=offscreen``) and applies live by re-rendering.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QImage, QPainter, QPainterPath, QPen, QTextBlockFormat,
                           QTextCharFormat, QTextCursor, QTextDocument, QTextOption)

from .style import SubtitleStyle

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
_loaded: list[str] | None = None


def load_fonts() -> list[str]:
    """Register the bundled Vazirmatn files with Qt (once). Returns the family names found."""
    global _loaded
    if _loaded is None:
        fams: list[str] = []
        for f in sorted(FONT_DIR.glob("*.ttf")):
            fid = QFontDatabase.addApplicationFont(str(f))
            if fid >= 0:
                fams += QFontDatabase.applicationFontFamilies(fid)
        _loaded = sorted(set(fams))
    return _loaded


def _qcolor(hexstr: str, opacity: float = 1.0) -> QColor:
    c = QColor(hexstr)
    if not c.isValid():
        c = QColor("#ffffff")
    c.setAlphaF(max(0.0, min(1.0, c.alphaF() * opacity)))
    return c


def _build_doc(segments: list[tuple[str, str | None]], st: SubtitleStyle, px: float, width: float,
               fill: bool, outline_px: float) -> QTextDocument:
    doc = QTextDocument()
    font = QFont(st.font)
    font.setPixelSize(max(6, int(round(px))))
    font.setWeight(QFont.Weight(max(1, min(1000, st.weight))))
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    doc.setDefaultFont(font)
    opt = QTextOption()
    opt.setTextDirection(Qt.LayoutDirection.RightToLeft)
    opt.setWrapMode(QTextOption.WrapMode.WordWrap)
    opt.setAlignment({"right": Qt.AlignmentFlag.AlignRight, "left": Qt.AlignmentFlag.AlignLeft}.get(
        st.align, Qt.AlignmentFlag.AlignHCenter))
    doc.setDefaultTextOption(opt)
    doc.setDocumentMargin(0)
    cur = QTextCursor(doc)
    for text, color in segments:
        fmt = QTextCharFormat()
        if fill:
            fmt.setForeground(_qcolor(color or st.text_color))
        else:                                              # outline pass: glyph + thick stroke in outline colour
            oc = _qcolor(st.outline_color, st.outline_opacity)
            fmt.setForeground(oc)
            pen = QPen(oc, outline_px * 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            fmt.setTextOutline(pen)
        cur.insertText(text, fmt)
    block = QTextBlockFormat()
    block.setLineHeight(px * st.line_spacing, QTextBlockFormat.LineHeightTypes.FixedHeight.value)   # x font size, not x font metrics
    block.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    cur.select(QTextCursor.SelectionType.Document)
    cur.mergeBlockFormat(block)
    doc.setTextWidth(width)
    return doc


def render_subtitle(segments: list[tuple[str, str | None]], st: SubtitleStyle, max_width: int, scale: float = 1.0,
                    dpr: float = 1.0) -> QImage:
    """segments: [(text, colour-or-None)] e.g. [("JASON: ", "#4fd1ff"), ("کجا می‌ری؟", None)].

    ``max_width``/size are PHYSICAL pixels; ``scale`` multiplies font/outline/padding (resolution
    independence); the returned image carries ``dpr`` so Qt shows it 1:1 on screen.
    """
    load_fonts()
    px = st.size * (scale if st.auto_scale else 1.0)
    pad = st.padding * (scale if st.auto_scale else 1.0)
    ow = st.outline_width * (scale if st.auto_scale else 1.0) if st.outline_enabled else 0.0
    margin = pad + ow
    text_w = max(40.0, max_width - 2 * margin)
    probe = _build_doc(segments, st, px, text_w, True, 0)
    content_w = min(text_w, probe.idealWidth() + 2)
    doc_fill = _build_doc(segments, st, px, content_w, True, 0)
    h = doc_fill.size().height()
    img_w, img_h = int(content_w + 2 * margin + 0.999), int(h + 2 * margin + 0.999)
    img = QImage(img_w, img_h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                     | QPainter.RenderHint.SmoothPixmapTransform)
    if st.bg_enabled:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_qcolor(st.bg_color, st.bg_opacity))
        p.drawRoundedRect(QRectF(0, 0, img_w, img_h), st.radius * scale, st.radius * scale)
    p.translate(margin, margin)
    if ow > 0 and st.outline_opacity > 0:
        _build_doc(segments, st, px, content_w, False, ow).drawContents(p)
    doc_fill.drawContents(p)
    p.end()
    img.setDevicePixelRatio(dpr)
    return img
