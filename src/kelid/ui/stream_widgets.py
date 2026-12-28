"""Small widgets of the stream view: tables, buttons and the field / value box (no logic)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from kelid.ui import theme
from kelid.ui.layout import style_table
from kelid.ui.safe_text import plain_tip

MODES = (("raw", "Raw"), ("text", "Text"), ("hex", "Hex"), ("json", "JSON"))


def button(text: str, object_name: str, accessible: str, checkable: bool = False, shortcut: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName(object_name)
    b.setAccessibleName(accessible)
    b.setCheckable(checkable)
    if shortcut:
        b.setShortcut(shortcut)
    return b


def data_table(accessible: str, columns: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(columns))
    t.setObjectName("pagedTable")
    t.setAccessibleName(accessible)
    t.setHorizontalHeaderLabels(columns)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.verticalHeader().setVisible(False)
    t.setAlternatingRowColors(True)
    t.setTabKeyNavigation(False)
    style_table(t)
    t.horizontalHeader().setStretchLastSection(True)
    t.setMinimumHeight(theme.HEADER_H + theme.ROW)
    return t


def fill_table(table: QTableWidget, rows: list[list[str]], tips: list[str] | None = None) -> None:
    table.blockSignals(True)
    table.setUpdatesEnabled(False)
    table.setRowCount(0)
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            item = QTableWidgetItem(cell)
            item.setToolTip(plain_tip(tips[r] if tips and c == 0 else cell[:2000]))
            table.setItem(r, c, item)
    for c in range(table.columnCount() - 1):
        table.resizeColumnToContents(c)
        table.setColumnWidth(c, min(table.columnWidth(c), 260))
    table.setUpdatesEnabled(True)
    table.blockSignals(False)


class FieldDetail(QWidget):
    """Field / value table and the selected value in the chosen decoding. ``on_field`` / ``on_mode`` are set
    by the view and receive ``where`` first."""

    def __init__(self, where: str):
        super().__init__()
        self.where = where
        self.on_field = None
        self.on_mode = None
        self.fields = data_table("Entry fields", ["Field", "Value"])
        self.fields.currentCellChanged.connect(
            lambda row, *_: self.on_field(self.where, row) if row >= 0 and self.on_field else None)
        self.note = QLabel(objectName="muted", wordWrap=True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setObjectName("valueEdit")
        self.text.setAccessibleName("Field value")
        self.text.setMinimumHeight(theme.ROW)
        self.modes = {}
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(theme.GAP_S // 2)
        for mode, label in MODES:
            b = button(label, "segBtn", f"Show the field value as {label}", checkable=True)
            b.clicked.connect(lambda _=False, m=mode: self.on_mode(self.where, m) if self.on_mode else None)
            self.modes[mode] = b
            bar.addWidget(b)
        bar.addStretch(1)
        value = QWidget()
        vl = QVBoxLayout(value)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(theme.GAP_S)
        vl.addLayout(bar)
        vl.addWidget(self.text, 1)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.fields)
        split.addWidget(value)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(theme.HANDLE_W)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(theme.GAP_S)
        col.addWidget(self.note)
        col.addWidget(split, 1)

    def show_fields(self, rows: list[list[str]], note: str) -> None:
        fill_table(self.fields, rows)
        if rows:
            self.fields.blockSignals(True)
            self.fields.setCurrentCell(0, 0)
            self.fields.blockSignals(False)
        self.note.setText(note)
        self.note.setVisible(bool(note))

    def show_value(self, text: str, mode: str) -> None:
        for m, b in self.modes.items():
            b.setChecked(m == mode)
        self.text.setPlainText(text)          # plain text only: stored values are untrusted
