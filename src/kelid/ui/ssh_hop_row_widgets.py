"""Widgets of one jump server in the Add/Edit server dialog. Only widgets: every decision is the presenter's."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QWidget)

from kelid.ui import theme
from kelid.ui.layout import style_combo
from kelid.ui.server_dialog_presenter import SshHopForm

SSH_AUTH_LABELS = (("Private key", "key"), ("SSH agent", "agent"), ("Password", "password"))


class SshHopRow(QGroupBox):
    def __init__(self, number: int, parent: QWidget | None = None):
        super().__init__(f"Jump server {number}", parent)
        self.host = QLineEdit(placeholderText="SSH server, reached through the one above")
        self.port = QLineEdit(objectName="shortEdit")
        self.user = QLineEdit(placeholderText="SSH user")
        self.auth = style_combo(QComboBox())
        for label, value in SSH_AUTH_LABELS:
            self.auth.addItem(label, value)
        self.key = QLineEdit(placeholderText="Private key file")
        self.secret = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.remove = QPushButton("Remove")
        self.origin: int | None = None
        self.saved = False
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        self._key_label, self._secret_label = QLabel("Key file"), QLabel("Password")
        self.key_row = QWidget()
        lay = QHBoxLayout(self.key_row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.GAP_S)
        lay.addWidget(self.key, 1)
        lay.addWidget(browse)
        form = QFormLayout(self)
        form.setHorizontalSpacing(theme.GAP_M)
        form.setVerticalSpacing(theme.GAP_M)
        host_row = QHBoxLayout()
        host_row.setSpacing(theme.GAP_S)
        host_row.addWidget(self.host, 3)
        host_row.addWidget(QLabel("Port"))
        host_row.addWidget(self.port, 1)
        form.addRow("SSH server", host_row)
        form.addRow("User", self.user)
        form.addRow("Login with", self.auth)
        form.addRow(self._key_label, self.key_row)
        form.addRow(self._secret_label, self.secret)
        form.addRow(self.remove)
        self.fields = {"host": self.host, "port": self.port, "user": self.user, "key_path": self.key}

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose file", str(Path.home() / ".ssh"))
        if path:
            self.key.setText(path)

    def set_hop(self, h: SshHopForm) -> None:
        self.host.setText(h.host)
        self.port.setText(h.port)
        self.user.setText(h.user)
        self.auth.setCurrentIndex(max(0, self.auth.findData(h.auth)))
        self.key.setText(h.key_path)
        self.secret.setText(h.secret)
        self.secret.setPlaceholderText("Saved in keychain. Leave empty to keep it" if h.saved else "")
        self.origin = h.origin
        self.saved = h.saved

    def get_hop(self) -> SshHopForm:
        return SshHopForm(host=self.host.text(), port=self.port.text(), user=self.user.text(),
                          auth=self.auth.currentData() or "key", key_path=self.key.text(), secret=self.secret.text(),
                          origin=self.origin, saved=self.saved)

    def show_auth(self, auth: str) -> None:
        self._key_label.setVisible(auth == "key")
        self.key_row.setVisible(auth == "key")
        self._secret_label.setVisible(auth != "agent")
        self.secret.setVisible(auth != "agent")
        self._secret_label.setText("Key passphrase" if auth == "key" else "Password")
