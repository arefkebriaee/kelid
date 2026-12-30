"""Qt view for publishing a message. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)

from kelid.ui.layout import value_font
from kelid.ui import theme


class PublishDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setModal(True)
        self.setWindowTitle("Publish message")
        self.setMinimumSize(*theme.MIN_EDIT_DIALOG)
        self.env = QLabel(objectName="envPill")
        self.server = QLabel(objectName="valueName")
        self.server.setTextFormat(Qt.TextFormat.PlainText)
        self.channel = QLineEdit(placeholderText="Channel name")
        self.channel.setAccessibleName("Channel")
        self.text_btn = QPushButton("Text", objectName="segBtn")
        self.raw_btn = QPushButton("Raw bytes", objectName="segBtn")
        self.modes = QButtonGroup(self)
        for b in (self.text_btn, self.raw_btn):
            b.setCheckable(True)
            self.modes.addButton(b)
        self.message = QPlainTextEdit()
        self.message.setAccessibleName("Message")
        self.message.setTabChangesFocus(True)
        self.status = QLabel(objectName="ok", wordWrap=True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.error = QLabel(objectName="error", wordWrap=True)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.info = QLabel(objectName="muted")
        self.close_btn = QPushButton("Close")
        self.publish = QPushButton("Publish", objectName="primary")
        for b in (self.text_btn, self.raw_btn, self.close_btn, self.publish):
            b.setAutoDefault(False)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL)
        lay.setSpacing(theme.GAP_M)
        head = QHBoxLayout()
        head.setSpacing(theme.GAP_S)
        head.addWidget(self.env, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self.server, 1)
        lay.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(theme.GAP_S)
        row.addWidget(self.channel, 10)
        row.addStretch(1)
        row.addWidget(self.text_btn)
        row.addWidget(self.raw_btn)
        lay.addLayout(row)
        lay.addWidget(self.message, 1)
        lay.addWidget(self.status)
        lay.addWidget(self.error)
        foot = QHBoxLayout()
        foot.setSpacing(theme.GAP_S)
        foot.addWidget(self.info, 1)
        foot.addWidget(self.close_btn)
        foot.addWidget(self.publish)
        lay.addLayout(foot)

        self.channel.textChanged.connect(lambda _t: self.presenter.on_changed())
        self.message.textChanged.connect(lambda: self.presenter.on_changed())
        self.text_btn.clicked.connect(lambda: self.presenter.on_mode_changed("text"))
        self.raw_btn.clicked.connect(lambda: self.presenter.on_mode_changed("raw"))
        self.publish.clicked.connect(lambda: self.presenter.on_publish())
        self.close_btn.clicked.connect(lambda: self.presenter.on_close())
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.publish.click)

    def set_value_font(self, family: str, size: int) -> None:
        value_font(self.message, family, size)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def reject(self) -> None:                      # Esc and the close button
        self.presenter.on_close() if self.presenter else super().reject()

    def set_identity(self, label: str, env: str, color: str) -> None:
        self.server.setText(f"Publish to {label}")
        self.env.setText(env.upper())
        self.env.setVisible(env == "prod")
        self.env.setStyleSheet(f"background: {color};")

    def set_channel(self, text: str) -> None:
        self.channel.blockSignals(True)
        self.channel.setText(text)
        self.channel.blockSignals(False)

    def get_channel(self) -> str:
        return self.channel.text()

    def get_message(self) -> str:
        return self.message.toPlainText()

    def set_message(self, text: str) -> None:
        self.message.blockSignals(True)
        self.message.setPlainText(text)
        self.message.blockSignals(False)

    def set_mode(self, mode: str) -> None:
        (self.raw_btn if mode == "raw" else self.text_btn).setChecked(True)

    def set_info(self, text: str) -> None:
        self.info.setText(text)

    def show_status(self, text: str) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def show_error(self, text: str) -> None:
        self.error.setText(text)

    def set_publish_enabled(self, on: bool) -> None:
        self.publish.setEnabled(on)

    def close_dialog(self) -> None:
        self.accept()
