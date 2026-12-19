"""Qt view of the Updates dialog. Only gets/sets widgets and forwards events to the presenter."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)

from kelid.ui import theme
from kelid.ui.layout import style_combo


class UpdateDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setWindowTitle("Updates")
        self.setMinimumSize(*theme.MIN_UPDATE_DIALOG)
        self.enabled = QCheckBox("Check for updates automatically")
        self.channel = style_combo(QComboBox())
        self.channel.addItems(["stable", "beta"])
        self.check_now = QPushButton("Check now", objectName="primary")
        self.close_btn = QPushButton("Close")
        self.status = QLabel(wordWrap=True)
        self.disclosure = QLabel(wordWrap=True, objectName="muted")
        row = QHBoxLayout()
        row.addWidget(QLabel("Channel"))
        row.addWidget(self.channel)
        row.addStretch(1)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.check_now)
        buttons.addWidget(self.close_btn)
        col = QVBoxLayout(self)
        for w in (self.enabled,):
            col.addWidget(w)
        col.addLayout(row)
        col.addWidget(self.status)
        col.addWidget(self.disclosure)
        col.addStretch(1)
        col.addLayout(buttons)
        self.enabled.toggled.connect(lambda on: self.presenter.on_enabled_changed(on))
        self.channel.activated.connect(lambda _i: self.presenter.on_channel_changed(self.channel.currentText()))
        self.check_now.clicked.connect(lambda: self.presenter.on_check_now())
        self.close_btn.clicked.connect(self.accept)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def show_settings(self, enabled: bool, channel: str, can_check: bool) -> None:
        for w in (self.enabled, self.channel):
            w.blockSignals(True)
        self.enabled.setChecked(enabled)
        self.channel.setCurrentText(channel)
        for w in (self.enabled, self.channel):
            w.blockSignals(False)
        self.check_now.setEnabled(can_check)          # the preferences stay editable; only the check needs keys

    def show_status(self, text: str) -> None:
        self.status.setText(text)

    def show_disclosure(self, text: str) -> None:
        self.disclosure.setText(text)

    def set_busy(self, busy: bool) -> None:
        self.check_now.setEnabled(not busy)

    def confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.StandardButton.Yes
