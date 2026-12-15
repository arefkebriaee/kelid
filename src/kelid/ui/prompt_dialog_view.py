"""Qt view for the one-line prompt dialog. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from kelid.ui import theme


class PromptDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setModal(True)
        self.setMinimumSize(*theme.MIN_PROMPT_DIALOG)
        self.body = QLabel(wordWrap=True)
        self.edit = QLineEdit()
        self.problem = QLabel(wordWrap=True)
        self.problem.setObjectName("error")
        self.problem.setVisible(False)
        self.ok = QPushButton("Continue", objectName="primary")
        self.cancel = QPushButton("Cancel")
        self.ok.setEnabled(False)
        self.ok.clicked.connect(lambda: self.presenter.on_ok(self.edit.text()))
        self.cancel.clicked.connect(lambda: self.presenter.on_cancel())
        self.edit.textChanged.connect(lambda t: self.presenter and self.presenter.on_text_changed(t))
        self.edit.returnPressed.connect(lambda: self.ok.isEnabled() and self.ok.click())
        row = QHBoxLayout()
        row.setSpacing(theme.GAP_S)
        row.addStretch(1)
        row.addWidget(self.cancel)
        row.addWidget(self.ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL)
        lay.setSpacing(theme.GAP_M)
        lay.addWidget(self.body)
        lay.addWidget(self.edit)
        lay.addWidget(self.problem)
        lay.addStretch(1)
        lay.addLayout(row)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def set_content(self, title: str, body: str, label: str, initial: str, ok_label: str) -> None:
        self.setWindowTitle(title)
        self.body.setText(body)
        self.edit.setAccessibleName(label)
        self.edit.blockSignals(True)
        self.edit.setText(initial)
        self.edit.blockSignals(False)
        self.edit.selectAll()
        self.edit.setFocus()
        self.ok.setText(ok_label)

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def set_ok_enabled(self, enabled: bool) -> None:
        self.ok.setEnabled(enabled)

    def close_dialog(self, accepted: bool) -> None:
        self.accept() if accepted else self.reject()
