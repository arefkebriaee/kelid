"""Qt view for the Databases dialog: a checklist of a server's databases. Only gets/sets widgets."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
                               QWidget)

from kelid.ui import theme
from kelid.ui.databases_dialog_presenter import DbRow

_DB = Qt.ItemDataRole.UserRole


class DatabasesDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setModal(True)
        self.setMinimumSize(*theme.MIN_DATABASES_DIALOG)
        self.list = QListWidget()
        self.list.setAccessibleName("Databases")
        self.note = QLabel("Unchecked databases are hidden from the sidebar. The database in use is always shown.",
                           wordWrap=True, objectName="muted")
        self.all_btn = QPushButton("Select all")
        self.non_empty_btn = QPushButton("Select non-empty")
        self.none_btn = QPushButton("Select none")
        self.apply_btn = QPushButton("Apply", objectName="primary")
        self.cancel_btn = QPushButton("Cancel")
        quick = QHBoxLayout()
        for b in (self.all_btn, self.non_empty_btn, self.none_btn):
            quick.addWidget(b)
        quick.addStretch(1)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.apply_btn)
        root = QVBoxLayout(self)
        root.setContentsMargins(*(theme.MARGIN_DIALOG,) * 4)
        root.setSpacing(theme.GAP_L)
        root.addLayout(quick)
        root.addWidget(self.list, 1)
        root.addWidget(self.note)
        root.addLayout(buttons)
        self.apply_btn.setDefault(True)
        self.all_btn.clicked.connect(lambda: self.presenter.on_select_all())
        self.non_empty_btn.clicked.connect(lambda: self.presenter.on_select_non_empty())
        self.none_btn.clicked.connect(lambda: self.presenter.on_select_none())
        self.apply_btn.clicked.connect(lambda: self.presenter.on_apply())
        self.cancel_btn.clicked.connect(lambda: self.presenter.on_cancel())

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def set_title(self, text: str) -> None:
        self.setWindowTitle(text)

    def set_rows(self, rows: list[DbRow]) -> None:
        self.list.clear()
        for r in rows:
            it = QListWidgetItem(r.label)
            it.setData(_DB, r.db)
            flags = Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
            it.setFlags(flags if r.enabled else Qt.ItemFlag.ItemIsEnabled)
            it.setCheckState(Qt.CheckState.Checked if r.checked else Qt.CheckState.Unchecked)
            if r.keys == 0 and r.enabled:
                it.setForeground(QColor("#9AA1B2"))
            self.list.addItem(it)

    def get_checked(self) -> list[int]:
        return [self.list.item(i).data(_DB) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]

    def set_all_checked(self, dbs: list[int]) -> None:
        keep = set(dbs)
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setCheckState(Qt.CheckState.Checked if it.data(_DB) in keep else Qt.CheckState.Unchecked)

    def close_dialog(self, accepted: bool) -> None:
        self.accept() if accepted else self.reject()
