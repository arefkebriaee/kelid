"""Row delegate painted with design-system dark tokens (03-design-system.md)."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPolygon
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from kelid.ui.keytree.model import ROLE_ROW

FG, MUTED, SEL, BAR = "#E8EAF0", "#9AA1B2", "#2A2F5C", "#8B93FF"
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
        self.f = QFont()
        self.f.setPixelSize(13)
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
        right = r.right() - 8
        vc = Qt.AlignmentFlag.AlignVCenter
        if is_folder:
            p.setFont(self.fs)
            p.setPen(QColor(MUTED))
            txt = f"{count:,}"
            w = p.fontMetrics().horizontalAdvance(txt)
            p.drawText(QRect(right - w, r.top(), w, r.height()), vc | Qt.AlignmentFlag.AlignRight, txt)
            right -= w + 8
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
        p.setFont(self.f)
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
        p.setPen(QColor(FG))
        rect = QRect(left, r.top(), max(10, right - left), r.height())
        p.drawText(rect, vc | Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, rect.width()))
        p.restore()
