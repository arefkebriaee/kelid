"""Qt drawer that lists the commands a server received. Only gets/sets widgets; forwards events."""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
                               QPushButton, QStackedWidget, QTableView, QToolButton, QVBoxLayout, QWidget)

from kelid.ui import theme
from kelid.ui.layout import card, style_table
from kelid.ui.safe_text import plain_labels

HEAD = ("Time", "Command", "Duration", "Result")


class _Model(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows: list[tuple] = []
        self.mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.mono.setPointSizeF(9.5)

    def set_rows(self, rows: list[tuple]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else 4

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return HEAD[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        seq, clock, line, dur, res, tip, status = self.rows[index.row()]
        c = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (clock, line, dur, res)[c]
        if role == Qt.ItemDataRole.ToolTipRole:
            return (line + (f"\n{tip}" if tip else "")) if c in (1, 3) else None
        if role == Qt.ItemDataRole.FontRole and c == 1:
            return self.mono
        if role == Qt.ItemDataRole.TextAlignmentRole and c == 2:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ForegroundRole and c == 3:
            return QColor({"error": "#FF8A80", "blocked": "#F5B544"}.get(status, "#B4BAC8"))
        return None


class CommandLogView(QWidget):
    def __init__(self):
        super().__init__()
        self.presenter = None
        self.toggle_button = None
        self.setObjectName("commandLog")
        self.title = QLabel(objectName="valueName")
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter commands (Ctrl+Shift+F)")
        self.filter.setClearButtonEnabled(True)
        self.filter.setAccessibleName("Command log filter")
        self.filter.textChanged.connect(lambda t: self.presenter.on_filter_changed(t))
        self.pause = QPushButton("Pause")
        self.pause.setObjectName("segBtn"); self.pause.setCheckable(True)
        self.pause.toggled.connect(lambda on: self.presenter.on_pause_toggled(on))
        self.clear = QPushButton("Clear")
        self.clear.clicked.connect(lambda: self.presenter.on_clear())
        self.copy = QPushButton(); self.copy.setObjectName("copyBtn"); self.copy.setText("Copy ▾")
        self.copy.setAccessibleName("Copy commands")
        menu = QMenu(self.copy)
        for label, fmt in (("Copy as redis-cli", "cli"), ("Copy row details", "details")):
            a = QAction(label, self); a.triggered.connect(lambda _=False, f=fmt: self._copy(f)); menu.addAction(a)
        self.copy.setMenu(menu)
        self.count = QLabel(objectName="muted")
        head = QHBoxLayout()
        head.setSpacing(theme.GAP_S)
        head.addWidget(self.title)
        head.addWidget(self.filter, 1)
        head.addWidget(self.pause); head.addWidget(self.clear); head.addWidget(self.copy)
        head.addWidget(self.count)

        self.model = _Model()
        self.table = QTableView()
        self.table.setObjectName("pagedTable")
        self.table.setAccessibleName("Command log table")
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().hide()
        style_table(self.table)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for i, w in ((0, 100), (2, 80), (3, 70)):
            h.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed); self.table.setColumnWidth(i, w)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.empty = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="muted", wordWrap=True)
        self.clear_filter = QPushButton("Clear filter")
        self.clear_filter.clicked.connect(lambda: (self.filter.clear(), self.presenter.on_clear_filter()))
        eb = QVBoxLayout(); eb.addStretch(1); eb.addWidget(self.empty); eb.addWidget(self.clear_filter, alignment=Qt.AlignmentFlag.AlignCenter); eb.addStretch(1)
        ew = QWidget(); ew.setLayout(eb)
        self.stack = QStackedWidget(); self.stack.addWidget(self.table); self.stack.addWidget(ew)
        self.stack_card = card(self.stack)
        self.note = QLabel(objectName="muted")
        self.status = QLabel(objectName="muted")
        foot = QHBoxLayout(); foot.setSpacing(theme.GAP_S); foot.addWidget(self.note, 1); foot.addWidget(self.status)

        col = QVBoxLayout(self)
        col.setContentsMargins(theme.MARGIN_PANEL, theme.GAP_S, theme.MARGIN_PANEL, theme.GAP_S)
        col.setSpacing(theme.GAP_S)
        col.addLayout(head); col.addWidget(self.stack_card, 1); col.addLayout(foot)
        self.setMinimumSize(theme.MIN_LOG_W, theme.MIN_LOG_H)
        plain_labels(self)
        QShortcut(QKeySequence("Ctrl+Shift+F"), self, activated=self.filter.setFocus)
        QShortcut(QKeySequence("Ctrl+C"), self.table, activated=lambda: self._copy("cli"))
        QShortcut(QKeySequence("Escape"), self, activated=self._escape)
        self.hide()

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def _escape(self) -> None:
        if self.filter.text():
            self.filter.clear()
        else:
            self.presenter.on_close()

    def _copy(self, fmt: str) -> None:
        seqs = [self.model.rows[i.row()][0] for i in self.table.selectionModel().selectedRows()]
        self.presenter.on_copy(seqs, fmt)

    # ---- view API used by the presenter ----------------------------------------------------
    def set_visible(self, visible: bool) -> None:
        self.setVisible(visible)
        if visible:
            QTimer.singleShot(0, self.table.scrollToBottom)

    def set_title(self, text: str) -> None:
        self.title.setText(text)

    def set_rows(self, rows: list[tuple]) -> None:
        bar = self.table.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 2
        sel = {self.model.rows[i.row()][0] for i in self.table.selectionModel().selectedRows()} if self.model.rows else set()
        self.model.set_rows(rows)
        if sel:
            for r, row in enumerate(rows):
                if row[0] in sel:
                    self.table.selectRow(r)
        elif follow:
            self.table.scrollToBottom()

    def set_summary(self, count: str, note: str, warn: bool, empty: str, clear_filter: bool) -> None:
        self.count.setText(count)
        self.note.setText(note)
        self.note.setStyleSheet("color: #F5B544;" if warn else "")
        self.empty.setText(empty)
        self.clear_filter.setVisible(clear_filter)
        self.stack.setCurrentIndex(1 if empty else 0)

    def set_toggle_text(self, text: str) -> None:
        if self.toggle_button is not None:
            self.toggle_button.setText(text)

    def set_paused(self, paused: bool) -> None:
        self.pause.setText("Resume" if paused else "Pause")

    def set_clipboard(self, text: str) -> None:
        QApplication.clipboard().setText(text)

    def show_status(self, text: str) -> None:
        self.status.setText(text)

    def focus_table(self) -> None:
        self.table.setFocus()
