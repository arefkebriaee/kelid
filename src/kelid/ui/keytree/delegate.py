"""Row delegate painted with design-system dark tokens (03-design-system.md)."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPolygon
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from kelid.ui.keytree.model import ROLE_ROW

FG, MUTED, SEL, BAR = "#E8EAF0", "#9AA1B2", "#2A2F5C", "#8B93FF"
HOVER, GUIDE, PILL = "#1B2030", "#232837", "#1B2030"
BADGE = {"string": "#7AA7FF", "hash": "#B79CFF", "list": "#4FD1C5", "set": "#E6C34D",
         "zset": "#F58BBE", "stream": "#FF9E64", "other": "#9AA1B2"}
CODE = {"string": "STR", "hash": "HASH", "list": "LIST", "set": "SET", "zset": "ZSET",
        "stream": "STRM", "other": "?"}
INDENT = 16


def format_ttl(ttl: int) -> str:
    if ttl < 0:
        return "no TTL"
    if ttl >= 86400:
        return f"{ttl // 86400}d"
    if ttl >= 3600:
        return f"{ttl // 3600}h"
    if ttl >= 60:
        return f"{ttl // 60}m"
    return f"{ttl}s"


class RowDelegate(QStyledItemDelegate):
    ROW_H = 26

    def __init__(self, parent=None):
        super().__init__(parent)
        self.f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.f.setPixelSize(12)
        self.fi = QFont(self.f)
        self.fi.setItalic(True)
        self.fb = QFont(self.f)
        self.fb.setWeight(QFont.Weight.DemiBold)
        self.fs = QFont()
        self.fs.setPixelSize(10)
        self.fs.setBold(True)

    def sizeHint(self, option, index):
        return QSize(100, self.ROW_H)

    def paint(self, p: QPainter, opt, index):
        name, is_folder, count, typ, ttl, depth, expanded, _full = index.data(ROLE_ROW)
        r = opt.rect
        p.save()
        if opt.state & QStyle.StateFlag.State_Selected:
            p.fillRect(r, QColor(SEL))
            p.fillRect(QRect(r.left(), r.top(), 3, r.height()), QColor(BAR))
        elif opt.state & QStyle.StateFlag.State_MouseOver:
            p.fillRect(r, QColor(HOVER))
        right = r.right() - 8
        vc = Qt.AlignmentFlag.AlignVCenter
        if is_folder:
            p.setFont(self.fs)
            txt = f"{count:,}"
            w = p.fontMetrics().horizontalAdvance(txt)
            pr = QRect(right - w - 12, r.top() + 5, w + 12, r.height() - 10)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(PILL))
            p.drawRoundedRect(pr, 8, 8)
            p.setPen(QColor(MUTED))
            p.drawText(pr, Qt.AlignmentFlag.AlignCenter, txt)
            right -= w + 20
        else:
            p.setFont(self.fs)
            fm = p.fontMetrics()
            ttxt = format_ttl(ttl)
            w = fm.horizontalAdvance(ttxt)
            p.setPen(QColor(MUTED))
            p.drawText(QRect(right - w, r.top(), w, r.height()), vc | Qt.AlignmentFlag.AlignRight, ttxt)
            right -= w + 10
            code = CODE[typ]
            bw = fm.horizontalAdvance(code) + 10
            br = QRect(right - bw, r.top() + 5, bw, r.height() - 10)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(BADGE[typ]))
            p.drawRoundedRect(br, 4, 4)
            p.setPen(QColor("#0F1219"))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, code)
            right -= bw + 8
        p.setPen(QColor(GUIDE))
        for d in range(depth):
            gx = r.left() + 12 + d * INDENT
            p.drawLine(gx, r.top(), gx, r.bottom())
        left = r.left() + 6 + depth * INDENT
        if is_folder:
            cx, cy = left + 6, r.center().y()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(MUTED))
            if expanded:
                p.drawPolygon(QPolygon([QPoint(cx - 4, cy - 2), QPoint(cx + 4, cy - 2), QPoint(cx, cy + 3)]))
            else:
                p.drawPolygon(QPolygon([QPoint(cx - 2, cy - 4), QPoint(cx - 2, cy + 4), QPoint(cx + 3, cy)]))
        left += 16
        empty = name == ""
        p.setFont(self.fi if empty else self.fb if is_folder else self.f)
        p.setPen(QColor(MUTED if empty else FG if is_folder else "#C9CEDA"))
        if empty:
            name = "(empty)"
        rect = QRect(left, r.top(), max(10, right - left), r.height())
        p.drawText(rect, vc | Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, rect.width()))
        p.restore()
