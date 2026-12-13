"""Design-system row delegate + app-level QSS (tokens inline, S1 only)."""
from __future__ import annotations
from PySide6.QtCore import Qt, QRect, QSize
from PySide6.QtGui import QColor, QPainter, QFont, QPen, QPolygon
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QStyledItemDelegate, QStyle
from keymodel import ROLE_ROW

TOK = {"bg": "#14171c", "fg": "#d7dce2", "muted": "#8b95a3", "sel": "#26456b", "bar": "#4aa3ff",
       "hover": "#1c2128"}
BADGE = {"string": "#2f7d4f", "hash": "#7a4fb0", "list": "#a56b1f", "set": "#1f6f8f",
         "zset": "#a03a5a", "stream": "#5b6b2a"}

QSS = f"""
QTreeView {{ background: {TOK['bg']}; color: {TOK['fg']}; alternate-background-color: {TOK['hover']};
            border: 0; outline: 0; font-size: 13px; }}
QTreeView::item:hover {{ background: {TOK['hover']}; }}
QTreeView::item:selected {{ background: {TOK['sel']}; }}
QScrollBar:vertical {{ background: {TOK['bg']}; width: 12px; }}
QScrollBar::handle:vertical {{ background: #3a4350; min-height: 24px; border-radius: 5px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
"""


INDENT = 16


class RowDelegate(QStyledItemDelegate):
    ROW_H = 26

    def __init__(self, parent=None):
        super().__init__(parent)
        self.f = QFont(); self.f.setPixelSize(13)
        self.fs = QFont(); self.fs.setPixelSize(10); self.fs.setBold(True)
        self.c_fg = QColor(TOK["fg"]); self.c_mu = QColor(TOK["muted"])
        self.c_sel = QColor(TOK["sel"]); self.c_bar = QColor(TOK["bar"])
        self.badge = {k: QColor(v) for k, v in BADGE.items()}

    def sizeHint(self, option, index):
        return QSize(100, self.ROW_H)

    def paint(self, p: QPainter, opt, index):
        d = index.data(ROLE_ROW)
        name, is_folder, count, typ, ttl = d[:5]
        depth, exp = (d[5], d[6]) if len(d) > 5 else (0, False)
        r = opt.rect
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        p.save()
        if selected:
            p.fillRect(r, self.c_sel)
            p.fillRect(QRect(r.left(), r.top(), 3, r.height()), self.c_bar)
        right = r.right() - 8
        if is_folder:
            p.setFont(self.fs); p.setPen(self.c_mu)
            txt = f"{count:,}"
            w = p.fontMetrics().horizontalAdvance(txt)
            p.drawText(QRect(right - w, r.top(), w, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, txt)
            right -= w + 8
            p.setFont(self.f); p.setPen(self.c_fg)
        else:
            p.setFont(self.fs)
            ttxt = "no TTL" if ttl < 0 else (f"{ttl // 3600}h" if ttl >= 3600 else f"{ttl // 60}m")
            fm = p.fontMetrics(); w = fm.horizontalAdvance(ttxt)
            p.setPen(self.c_mu)
            p.drawText(QRect(right - w, r.top(), w, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, ttxt)
            right -= w + 10
            bw = fm.horizontalAdvance(typ) + 10
            br = QRect(right - bw, r.top() + 5, bw, r.height() - 10)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(self.badge[typ]); p.drawRoundedRect(br, 4, 4)
            p.setPen(QColor("#ffffff")); p.drawText(br, Qt.AlignmentFlag.AlignCenter, typ)
            right -= bw + 8
            p.setFont(self.f); p.setPen(self.c_fg)
        fm = p.fontMetrics()
        left = r.left() + 6 + depth * INDENT
        if len(d) > 5 and is_folder:
            cx, cy = left + 6, r.center().y()
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(self.c_mu)
            if exp:
                p.drawPolygon(QPolygon([QPoint(cx - 4, cy - 2), QPoint(cx + 4, cy - 2), QPoint(cx, cy + 3)]))
            else:
                p.drawPolygon(QPolygon([QPoint(cx - 2, cy - 4), QPoint(cx - 2, cy + 4), QPoint(cx + 3, cy)]))
        if len(d) > 5:
            left += 16
        p.setPen(self.c_fg)
        rect = QRect(left, r.top(), max(10, right - left), r.height())
        p.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(name, Qt.TextElideMode.ElideMiddle, rect.width()))
        p.restore()
