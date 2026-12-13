"""S3 spike: read-only value viewer with bidi base direction and an
"invisible characters" mode. THROWAWAY code, written to answer questions.

Core design (the part worth keeping if the approach is accepted):
  * The ORIGINAL str is the single source of truth and is never modified.
  * The QTextDocument holds a DISPLAY string derived from it. Each display
    code point carries an (orig_lo, orig_hi) code-point range, or None for
    inserted label characters.
  * Copy never asks Qt for text: it maps the selection (UTF-16 offsets in the
    display document) back to an original slice. Qt's own copy mangles NBSP,
    CR, CRLF, U+2028, U+2029 (see README) and would copy inserted labels.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from PySide6.QtCore import QMimeData, Qt, QRect, QPoint
from PySide6.QtGui import QColor, QFont, QPainter, QTextCharFormat, QTextCursor, QTextOption
from PySide6.QtWidgets import QPlainTextEdit

# ---------------------------------------------------------------- invisibles
NAMES = {
    0x00A0: "NBSP", 0x00AD: "SHY", 0x061C: "ALM", 0x180E: "MVS", 0x200B: "ZWSP",
    0x200C: "ZWNJ", 0x200D: "ZWJ", 0x200E: "LRM", 0x200F: "RLM",
    0x2028: "LS", 0x2029: "PS", 0x202A: "LRE", 0x202B: "RLE", 0x202C: "PDF",
    0x202D: "LRO", 0x202E: "RLO", 0x202F: "NNBSP", 0x2060: "WJ",
    0x2066: "LRI", 0x2067: "RLI", 0x2068: "FSI", 0x2069: "PDI", 0xFEFF: "BOM",
    0x0085: "NEL", 0x2002: "ENSP", 0x2003: "EMSP", 0x2009: "THSP", 0x200A: "HSP",
    0x3000: "IDSP", 0x2061: "FA", 0x2062: "IT", 0x2063: "IS", 0x2064: "IP", 0x1D173: "BMBEG",
}
# Arabic-script runs (Arabic, Supplement, Ext-A, presentation forms) plus ZWNJ/ZWJ so the run is not split.
ARABIC_RUN = re.compile("[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff\u200c\u200d]+")
BIDI_CONTROLS = frozenset(list(range(0x202A, 0x202F)) + list(range(0x2066, 0x206A)))


def is_label_invisible(cp: int) -> bool:
    """Format chars (Cf), non-plain-space separators (Zs/Zl/Zp) and NEL get a label."""
    if cp == 0x20:
        return False
    if cp == 0x85:
        return True
    cat = unicodedata.category(chr(cp))
    return cat in ("Cf", "Zs", "Zl", "Zp")


def label(cp: int) -> str:
    return NAMES.get(cp) or f"U+{cp:04X}"


def contains_bidi_controls(text: str) -> bool:
    """FR-VAL-016 warning flag."""
    return any(ord(c) in BIDI_CONTROLS for c in text)


# ---------------------------------------------------------------- display map
@dataclass
class Display:
    text: str                # display string given to QTextDocument
    cps: list                # display code points -> (orig_lo, orig_hi) or None
    u16: list                # UTF-16 start offset of each display code point
    u16_len: int

    def orig_slice(self, text: str, sel_start: int, sel_end: int) -> str:
        """Map a selection in display UTF-16 offsets to the original string."""
        lo = hi = None
        for k, rng in enumerate(self.cps):
            if rng is None:
                continue
            if sel_start <= self.u16[k] < sel_end:
                if lo is None:
                    lo = rng[0]
                hi = rng[1]
        if lo is None:
            return ""
        return "".join(text[lo:hi])


EXACT_MIME = "application/x-kelid-text"
INV_MODES = ("off", "native", "overlay", "inline")


def build_display(text: str, inv_mode: str) -> Display:
    """inv_mode: off | native | overlay | inline.
    native/overlay: display text == original (except structural substitutions);
    inline: labels are inserted after the retained invisible character."""
    show = inv_mode != "off"
    out, cps = [], []

    def emit(ch, rng):
        out.append(ch)
        cps.append(rng)

    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        cp = ord(ch)
        if ch == "\r":
            if i + 1 < n and text[i + 1] == "\n":
                if show:
                    emit("␍", (i, i + 1))      # ␍ then the real break
                    emit("\n", (i + 1, i + 2))
                else:
                    emit("\n", (i, i + 2))          # Qt would do this anyway
                i += 2
                continue
            emit("␍" if show else "\n", (i, i + 1))
            if show:
                emit("\n", None)
            i += 1
            continue
        if show and (cp in (0x2028, 0x85)):
            emit("⏎", (i, i + 1))              # ⏎ visible glyph
            emit("\n", None)
            i += 1
            continue
        if show and cp == 0x2029:
            emit("¶", (i, i + 1))              # ¶
            emit("\n", None)
            i += 1
            continue
        if show and cp < 0x20 and ch not in "\n\t":
            emit(chr(0x2400 + cp), (i, i + 1))      # control pictures
            i += 1
            continue
        if show and cp == 0x7F:
            emit("␡", (i, i + 1))
            i += 1
            continue
        if cp == 0xFEFF and not out:
            # QTextDocument silently strips a leading U+FEFF (S3 finding). Show a
            # zero-width stand-in (U+2060) so the document length stays 1:1.
            emit("\u2060", (i, i + 1))
        else:
            emit(ch, (i, i + 1))
        if inv_mode == "inline" and is_label_invisible(cp):
            # LRI keeps the label LTR and isolated from surrounding bidi state.
            for c in "⁦[" + label(cp) + "]⁩":
                emit(c, None)
        i += 1
    s = "".join(out)
    u16, off = [], 0
    for c in s:
        u16.append(off)
        off += 2 if ord(c) > 0xFFFF else 1
    return Display(s, cps, u16, off)


# ---------------------------------------------------------------- the widget
class ValueViewer(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self._orig = ""
        self._disp: Display = build_display("", "off")
        self._dir = "ltr"
        self._inv = "off"
        self._script_font = None   # family used only for Arabic-script runs (None = whatever Qt/fontconfig picks)
        self.mapped_copy = True   # False = Qt's default copy (for comparison)
        self.setDirection("ltr")

    # --- state
    def setValue(self, text: str):
        self._orig = text
        self._render()

    def value(self) -> str:
        return self._orig

    def setScriptFont(self, family):
        """Apply `family` only to Arabic-script runs (display formatting; text and copy unaffected).
        Needed because a monospace primary font that HAS Arabic glyphs (DejaVu Sans Mono) wins over
        fontconfig fallback and renders Persian poorly (see README)."""
        self._script_font = family
        self._render()

    def setInvisibleMode(self, mode: str):
        assert mode in INV_MODES
        self._inv = mode
        self._render()

    def setDirection(self, d: str):
        assert d in ("ltr", "auto", "rtl")
        self._dir = d
        opt = self.document().defaultTextOption()
        opt.setTextDirection({"ltr": Qt.LeftToRight, "rtl": Qt.RightToLeft, "auto": Qt.LayoutDirectionAuto}[d])
        flags = QTextOption.Flags()
        if self._inv == "native":
            flags |= QTextOption.ShowDefaultIgnorables
        opt.setFlags(flags)
        opt.setAlignment(Qt.AlignRight if d == "rtl" else Qt.AlignLeft)
        self.document().setDefaultTextOption(opt)
        # NOTE (finding): QPlainTextEdit ignores per-block alignment, so AUTO stays start=left for
        # every paragraph. QTextEdit aligns AUTO paragraphs to their own start side natively
        # (see probe_alignment.py). Only the document-level alignment for RTL is applied here.
        self.viewport().update()

    def _render(self):
        self._disp = build_display(self._orig, self._inv)
        self.setPlainText(self._disp.text)
        self.setDirection(self._dir)  # re-apply flags (native depends on mode)
        if self._script_font:
            fmt = QTextCharFormat()
            fmt.setFontFamilies([self._script_font])
            cur = QTextCursor(self.document())
            cur.beginEditBlock()
            for m in ARABIC_RUN.finditer(self._disp.text):
                # regex index is in code points; the Arabic ranges are all BMP, but earlier astral
                # chars shift UTF-16 offsets, so convert through the display map.
                a = self._disp.u16[m.start()]
                b = self._disp.u16[m.end() - 1] + 1
                cur.setPosition(a)
                cur.setPosition(b, QTextCursor.KeepAnchor)
                cur.mergeCharFormat(fmt)
            cur.endEditBlock()

    # --- copy
    def selection_offsets(self):
        c = self.textCursor()
        return c.selectionStart(), c.selectionEnd()

    def selected_original(self) -> str:
        s, e = self.selection_offsets()
        return self._disp.orig_slice(self._orig, s, e)

    def createMimeDataFromSelection(self) -> QMimeData:
        if not self.mapped_copy:
            return super().createMimeDataFromSelection()
        md = QMimeData()
        txt = self.selected_original()
        md.setText(txt)  # text/plain only; never HTML. NOTE: Qt drops a leading U+FEFF here
        md.setData(EXACT_MIME, txt.encode("utf-8", "surrogatepass"))  # byte-exact channel
        return md

    def insertFromMimeData(self, source):  # read-only anyway; belt and braces
        pass

    # --- overlay painting
    def paintEvent(self, ev):
        super().paintEvent(ev)
        if self._inv != "overlay":
            return
        p = QPainter(self.viewport())
        f = QFont(self.font())
        f.setPointSizeF(max(6.0, self.font().pointSizeF() * 0.55))
        p.setFont(f)
        fm = p.fontMetrics()
        vp_h = self.viewport().height()
        block = self.firstVisibleBlock()
        while block.isValid():
            geo = self.blockBoundingGeometry(block).translated(self.contentOffset())
            if geo.top() > vp_h:
                break
            if geo.bottom() >= 0:
                text = block.text()
                last_right = -10**6
                last_line = -1
                for idx, ch in enumerate(text):
                    cp = ord(ch)
                    if not (is_label_invisible(cp) and cp not in (0x2028, 0x2029, 0x85)):
                        continue
                    cur = QTextCursor(block)
                    cur.setPosition(block.position() + idx)
                    r = self.cursorRect(cur)
                    txt = label(cp)
                    w = fm.horizontalAdvance(txt) + 4
                    h = fm.height()
                    x = r.x() - w // 2
                    if r.y() == last_line and x < last_right + 1:
                        x = last_right + 1
                    last_right, last_line = x + w, r.y()
                    box = QRect(x, r.y() - 1, w, h)
                    col = QColor("#7a5cc7") if cp in BIDI_CONTROLS else QColor("#c46a00")
                    bg = QColor(col)
                    bg.setAlpha(45)
                    p.fillRect(box, bg)
                    p.setPen(col)
                    p.drawRect(box.adjusted(0, 0, -1, -1))
                    p.drawText(box, Qt.AlignCenter, txt)
            block = block.next()
        p.end()
