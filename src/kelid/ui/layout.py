"""Small layout helpers shared by the views (no logic, only sizes from ``theme``)."""
from __future__ import annotations

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QComboBox, QFrame, QStyledItemDelegate, QTableView, QVBoxLayout, QWidget

from kelid.ui import theme


def card(inner: QWidget) -> QFrame:
    """A rounded container around a data view. QSS cannot clip children to a rounded border,
    so the view sits inset by ``CARD_PAD`` to stay inside the curve."""
    frame = QFrame()
    frame.setObjectName("card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(theme.CARD_PAD, theme.CARD_PAD, theme.CARD_PAD, theme.CARD_PAD)
    lay.setSpacing(0)
    lay.addWidget(inner)
    return frame


def style_combo(combo: QComboBox) -> QComboBox:
    """Without a plain styled delegate Qt ignores the stylesheet's item colours in the popup
    (the current item then shows the combo's own background instead of the selection colour)."""
    combo.setItemDelegate(QStyledItemDelegate(combo))
    return combo


def style_table(table: QTableView) -> None:
    """Row and header heights from the design tokens."""
    table.verticalHeader().setDefaultSectionSize(theme.ROW)
    table.verticalHeader().setMinimumSectionSize(theme.ROW)
    h = table.horizontalHeader()
    h.setMinimumHeight(theme.HEADER_H)
    h.setFixedHeight(theme.HEADER_H)


def value_font(widget: QWidget, family: str, size: int) -> None:
    """The font of a value view or editor (FR-PREF-008). Set as a style sheet: the app's sheet overrides setFont."""
    fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()
    names = ", ".join('"%s"' % n.replace("\\", "").replace('"', "") for n in ([family] if family else []) + [fixed])
    widget.setStyleSheet(f"{type(widget).__name__} {{ font-family: {names}; font-size: {size}px; }}")
