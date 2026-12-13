"""Qt view for the conflict dialog. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from kelid.ui import theme


class ConflictDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setModal(True)
        self.setWindowTitle("The value changed")
        self.setMinimumSize(*theme.MIN_CONFLICT_DIALOG)
        self.head = QLabel(wordWrap=True)
        self.panes = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.GAP_M)
        for col, (name, title) in enumerate((("loaded", "When you opened it"), ("current", "Stored now"),
                                             ("mine", "Your edit"))):
            box = QPlainTextEdit(readOnly=True)
            box.setAccessibleName(title)
            self.panes[name] = box
            grid.addWidget(QLabel(title), 0, col)
            grid.addWidget(box, 1, col)
        self.reload_btn = QPushButton("Reload (discard my edit)")
        self.overwrite_btn = QPushButton("Overwrite…", objectName="primary")
        self.cancel_btn = QPushButton("Cancel")
        self.reload_btn.clicked.connect(lambda: self.presenter.on_choose("reload"))
        self.overwrite_btn.clicked.connect(lambda: self.presenter.on_choose("overwrite"))
        self.cancel_btn.clicked.connect(lambda: self.presenter.on_choose("cancel"))
        row = QHBoxLayout()
        row.setSpacing(theme.GAP_S)
        row.addStretch(1)
        for b in (self.reload_btn, self.cancel_btn, self.overwrite_btn):
            row.addWidget(b)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL)
        lay.setSpacing(theme.GAP_M)
        lay.addWidget(self.head)
        lay.addLayout(grid, 1)
        lay.addLayout(row)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def set_content(self, key: str, loaded: str, current: str, mine: str) -> None:
        self.head.setText(f"Another client changed {key} after you opened it. Nothing was written.")
        self.panes["loaded"].setPlainText(loaded)
        self.panes["current"].setPlainText(current)
        self.panes["mine"].setPlainText(mine)

    def close_dialog(self, choice: str) -> None:
        self.accept() if choice != "cancel" else self.reject()
