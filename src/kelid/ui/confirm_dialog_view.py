"""Qt view for the review / confirm dialog. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from kelid.ui import theme


class ConfirmDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setModal(True)
        self.setMinimumSize(*theme.MIN_CONFIRM_DIALOG)
        self.body = QLabel(wordWrap=True)
        self.commands = QPlainTextEdit(readOnly=True)
        self.commands.setMinimumHeight(180)            # the whole command should be readable without scrolling
        self.commands.setAccessibleName("Commands that will be sent")
        self.skip = QCheckBox()
        self.skip.setVisible(False)
        self.option = QCheckBox()
        self.option.setVisible(False)
        self.typed_label = QLabel()
        self.typed = QLineEdit()
        self.typed.setAccessibleName("Confirmation text")
        self.ok = QPushButton("Confirm", objectName="primary")
        self.cancel = QPushButton("Cancel")
        self.ok.setEnabled(False)
        self.ok.clicked.connect(lambda: self.presenter.on_ok(self.typed.text(), self.skip.isChecked(), self.option.isChecked()))
        self.cancel.clicked.connect(lambda: self.presenter.on_cancel())
        self.typed.textChanged.connect(lambda t: self.presenter.on_typed(t))
        self.typed.returnPressed.connect(lambda: self.ok.isEnabled() and self.ok.click())
        row = QHBoxLayout()
        row.setSpacing(theme.GAP_S)
        row.addStretch(1)
        row.addWidget(self.cancel)
        row.addWidget(self.ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL)
        lay.setSpacing(theme.GAP_M)
        lay.addWidget(self.body)
        lay.addWidget(self.commands, 1)
        lay.addWidget(self.option)
        lay.addWidget(self.skip)
        lay.addWidget(self.typed_label)
        lay.addWidget(self.typed)
        lay.addLayout(row)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    # ---- view API used by the presenter
    def set_content(self, title: str, body: str, commands: list[str], ok_label: str, destructive: bool) -> None:
        self.setWindowTitle(title)
        self.body.setText(body)
        self.commands.setPlainText("\n".join(commands))
        self.commands.setVisible(bool(commands))
        self.ok.setText(ok_label)
        self.ok.setProperty("destructive", destructive)

    def set_skip_option(self, label: str) -> None:
        self.skip.setText(label)
        self.skip.setAccessibleName(label)
        self.skip.setVisible(bool(label))
        self.skip.setChecked(False)

    def set_option(self, label: str) -> None:
        self.option.setText(label)
        self.option.setAccessibleName(label)
        self.option.setVisible(bool(label))
        self.option.setChecked(False)

    def set_typed_prompt(self, prompt: str) -> None:
        self.typed_label.setText(prompt)
        self.typed_label.setVisible(bool(prompt))
        self.typed.setVisible(bool(prompt))
        if prompt:
            self.typed.setFocus()

    def set_ok_enabled(self, enabled: bool) -> None:
        self.ok.setEnabled(enabled)

    def close_dialog(self, accepted: bool) -> None:
        self.accept() if accepted else self.reject()
