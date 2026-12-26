"""Qt view for the Add/Edit server dialog. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from kelid.ui import theme
from kelid.ui.layout import style_combo
from kelid.domain.profile import ENV_COLORS, ENV_TAGS, RESP_MODES, SERVER_COLORS
from kelid.ui.server_dialog_presenter import ServerForm, SshHopForm
from kelid.ui.ssh_hop_row_widgets import SSH_AUTH_LABELS, SshHopRow



def _repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


class _Swatch(QAbstractButton):
    """A round, self-painted color chip (not a QPushButton, so the theme's button rules do not apply)."""

    def __init__(self, value: str, label: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self._value = value
        self._label = label
        self.setCheckable(True)

    def set_value(self, value: str) -> None:
        self._value = value
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(24, 24)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ring = QColor("#FFFFFF") if self.isChecked() else QColor(0, 0, 0, 0)
        p.setPen(QPen(ring, 2))
        p.setBrush(QColor(self._value))
        p.drawEllipse(self.rect().adjusted(2, 2, -2, -2))
        if self._label:
            p.setPen(QColor("#FFFFFF"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._label)


class ServerDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setMinimumSize(*theme.MIN_SERVER_DIALOG)
        self.setModal(True)

        self.url = QLineEdit(placeholderText="Paste redis://user:pass@host:6379/0 or rediss://… to fill the form")
        self.url_error = QLabel(objectName="error")
        self.name = QLineEdit(placeholderText="e.g. Production cache")
        self.host = QLineEdit()
        self.port = QLineEdit(objectName="shortEdit")
        self.db = QLineEdit(objectName="shortEdit")
        self.username = QLineEdit(placeholderText="empty = default user")
        self.password = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.env = style_combo(QComboBox())
        self.env.addItems(ENV_TAGS)
        self.preview_writes = QCheckBox("Show the command preview before each write")
        self._color = ""                                    # "" = the environment color
        self.color = QWidget()                              # a row of swatches: Auto + ten colors
        self._swatches: dict[str, QAbstractButton] = {}
        color_row = QHBoxLayout(self.color)
        color_row.setContentsMargins(0, 0, 0, 0)
        color_row.setSpacing(6)
        self._auto_btn = QPushButton("Auto", checkable=True)
        self._auto_btn.setToolTip("Use the environment color")
        self._auto_btn.clicked.connect(lambda: self._pick_color(""))
        color_row.addWidget(self._auto_btn)
        for label, value in SERVER_COLORS:
            b = _Swatch(value)
            b.setToolTip(f"{label} {value}")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, v=value: self._pick_color(v))
            self._swatches[value] = b
            color_row.addWidget(b)
        color_row.addStretch(1)
        self.connect_timeout = QLineEdit()
        self.command_timeout = QLineEdit()
        self.resp = style_combo(QComboBox())
        self.resp.addItems(RESP_MODES)

        self.dangerous = QPlainTextEdit()
        self.dangerous.setFixedHeight(120)
        self.dangerous.setAccessibleName("Dangerous console commands")
        self.dangerous.setToolTip("One command per line, such as CONFIG SET. On a prod server the console asks for the typed "
                                  "server name before it sends one; on stage it asks for a confirmation. # starts a comment.")
        self.dangerous_reset = QPushButton("Restore the default list")

        self.tls = QCheckBox("Use TLS")
        self.tls_ca = QLineEdit(placeholderText="CA file (empty = system trust store)")
        self.tls_cert = QLineEdit(placeholderText="Client certificate (mutual TLS, optional)")
        self.tls_key = QLineEdit(placeholderText="Client key (optional)")
        self.tls_sni = QLineEdit(placeholderText="Server name override (SNI, optional)")
        self.tls_skip = QCheckBox("Skip certificate verification (insecure)")
        self.skip_warning = QLabel("Verification is off: the server identity is not checked.", objectName="warn")

        self.ssh = QCheckBox("Connect through an SSH server")
        self.ssh_host = QLineEdit(placeholderText="SSH server, for example bastion.example.com")
        self.ssh_port = QLineEdit(objectName="shortEdit")
        self.ssh_user = QLineEdit(placeholderText="SSH user")
        self.ssh_auth = style_combo(QComboBox())
        for label, value in SSH_AUTH_LABELS:
            self.ssh_auth.addItem(label, value)
        self.ssh_key = QLineEdit(placeholderText="Private key file, for example ~/.ssh/id_ed25519")
        self.ssh_secret = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.ssh_secret_label = QLabel("Password")
        self.ssh_forget = QPushButton("Forget host key")
        self.ssh_forget.setToolTip("Remove the trusted key of this SSH server, so Kelid asks again. "
                                   "Use it after the server was rebuilt or its key was replaced on purpose.")
        self.ssh_add = QPushButton("Add jump server")
        self.ssh_add.setToolTip("Reach the server through one more SSH server: Kelid logs in to the first, then through it to the next.")
        self._hop_rows: list[SshHopRow] = []
        self.ssh_hint = QLabel("The Redis host and port above are the address as the last SSH server sees it. "
                               "Kelid asks you to trust the SSH server's key the first time, and refuses a changed key.",
                               wordWrap=True, objectName="muted")

        self._fields = {
            "name": self.name, "host": self.host, "port": self.port, "db": self.db,
            "connect_timeout": self.connect_timeout, "command_timeout": self.command_timeout,
            "color": self.color, "tls_cert_file": self.tls_cert, "dangerous": self.dangerous,
            "ssh_host": self.ssh_host, "ssh_port": self.ssh_port, "ssh_user": self.ssh_user, "ssh_key_path": self.ssh_key,
        }
        self._ssh_widgets: list[QWidget] = [self.ssh_host, self.ssh_port, self.ssh_user, self.ssh_auth, self.ssh_key,
                                            self.ssh_secret, self.ssh_forget, self.ssh_add]
        self._tls_widgets: list[QWidget] = [self.tls_ca, self.tls_cert, self.tls_key, self.tls_sni, self.tls_skip]

        main = QFormLayout()
        self._spaced(main)
        main.addRow("URL", self.url)
        main.addRow("", self.url_error)
        main.addRow("Name", self.name)
        host_row = QHBoxLayout()
        host_row.setSpacing(theme.GAP_S)
        host_row.addWidget(self.host, 3)
        host_row.addWidget(QLabel("Port"))
        host_row.addWidget(self.port, 1)
        host_row.addWidget(QLabel("DB"))
        host_row.addWidget(self.db, 1)
        main.addRow("Host", host_row)
        main.addRow("Username", self.username)
        main.addRow("Password", self.password)
        main.addRow("Environment", self.env)
        main.addRow("", self.preview_writes)
        main.addRow("Color", self.color)

        ssh_box = QGroupBox("SSH tunnel")
        ssh_form = QFormLayout(ssh_box)
        self._spaced(ssh_form)
        ssh_form.addRow(self.ssh)
        ssh_host_row = QHBoxLayout()
        ssh_host_row.setSpacing(theme.GAP_S)
        ssh_host_row.addWidget(self.ssh_host, 3)
        ssh_host_row.addWidget(QLabel("Port"))
        ssh_host_row.addWidget(self.ssh_port, 1)
        ssh_form.addRow("SSH server", ssh_host_row)
        ssh_form.addRow("User", self.ssh_user)
        ssh_form.addRow("Login with", self.ssh_auth)
        self.ssh_key_label = QLabel("Key file")
        self.ssh_key_row = self._with_browse(self.ssh_key, self._ssh_widgets)
        ssh_form.addRow(self.ssh_key_label, self.ssh_key_row)
        ssh_form.addRow(self.ssh_secret_label, self.ssh_secret)
        self._hops_box = QVBoxLayout()                 # the jump servers, rebuilt by set_ssh_more
        ssh_form.addRow(self._hops_box)
        ssh_form.addRow(self.ssh_add)
        ssh_form.addRow(self.ssh_hint)
        ssh_form.addRow(self.ssh_forget)

        tls_box = QGroupBox("TLS")
        tls_form = QFormLayout(tls_box)
        self._spaced(tls_form)
        tls_form.addRow(self.tls)
        tls_form.addRow("CA file", self._with_browse(self.tls_ca))
        tls_form.addRow("Client cert", self._with_browse(self.tls_cert))
        tls_form.addRow("Client key", self._with_browse(self.tls_key))
        tls_form.addRow("Server name", self.tls_sni)
        tls_form.addRow(self.tls_skip)
        tls_form.addRow(self.skip_warning)

        safe_box = QGroupBox("Console: dangerous commands")
        safe_form = QVBoxLayout(safe_box)
        safe_form.addWidget(QLabel("The console asks before it sends one of these (one per line; prod asks for the server name, "
                                   "stage for a confirmation, dev and local do not ask).", wordWrap=True))
        safe_form.addWidget(self.dangerous)
        safe_form.addWidget(self.dangerous_reset, 0, Qt.AlignmentFlag.AlignLeft)
        self.dangerous_reset.clicked.connect(lambda: self.presenter.on_dangerous_reset())

        adv = QGroupBox("Advanced")
        adv_form = QFormLayout(adv)
        self._spaced(adv_form)
        adv_form.addRow("Connect timeout (s)", self.connect_timeout)
        adv_form.addRow("Command timeout (s)", self.command_timeout)
        adv_form.addRow("Protocol (RESP)", self.resp)

        self.status = QLabel(wordWrap=True)
        self.status.setTextInteractionFlags(self.status.textInteractionFlags()
                                            | self.status.textInteractionFlags().TextSelectableByMouse)
        self.test_btn = QPushButton("Test connection")
        self.save_btn = QPushButton("Save", objectName="primary")
        self.save_btn.setDefault(True)
        self.cancel_btn = QPushButton("Cancel")
        buttons = QHBoxLayout()
        buttons.setSpacing(theme.GAP_S)
        buttons.addWidget(self.test_btn)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.save_btn)

        body = QWidget()                                  # the form scrolls; the buttons stay in view
        form = QVBoxLayout(body)
        form.setContentsMargins(0, 0, theme.GAP_M, 0)
        form.setSpacing(theme.GAP_L)
        form.addLayout(main)
        form.addWidget(ssh_box)
        form.addWidget(tls_box)
        form.addWidget(safe_box)
        form.addWidget(adv)
        form.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("formScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(body)
        root = QVBoxLayout(self)
        root.setContentsMargins(*(theme.MARGIN_DIALOG,) * 4)
        root.setSpacing(theme.GAP_L)
        root.addWidget(self.scroll, 1)
        root.addWidget(self.status)                       # outside the scroll area: the result of Test connection is never below the fold
        root.addLayout(buttons)
        self.status.setVisible(False)
        self.resize(theme.MIN_SERVER_DIALOG[0], 780)

        self._pick_color("")
        self.env.currentTextChanged.connect(self._sync_auto_color)

        # events -> presenter (resolved lazily so the presenter can be attached after construction)
        self.url.textChanged.connect(lambda t: self.presenter.on_url_pasted(t))
        self.tls.toggled.connect(lambda c: self.presenter.on_tls_toggled(c))
        self.ssh_add.clicked.connect(lambda: self.presenter.on_ssh_add_hop_clicked())
        self.ssh_forget.clicked.connect(lambda: self.presenter.on_forget_host_keys_clicked())
        self.ssh.toggled.connect(lambda c: self.presenter.on_ssh_toggled(c))
        self.ssh_auth.currentIndexChanged.connect(lambda _i: self.presenter.on_ssh_auth_changed(self.ssh_auth.currentData()))
        self.tls_skip.toggled.connect(lambda c: self.presenter.on_skip_verify_toggled(c))
        self.test_btn.clicked.connect(lambda: self.presenter.on_test_clicked())
        self.save_btn.clicked.connect(lambda: self.presenter.on_save_clicked())
        self.cancel_btn.clicked.connect(lambda: self.presenter.on_cancel_clicked())
        self.rejected.connect(lambda: None)

    def _env_color(self) -> str:
        return ENV_COLORS.get(self.env.currentText(), ENV_COLORS["other"])

    def _sync_auto_color(self, _env: str = "") -> None:
        self._pick_color(self._color)               # Auto follows the environment: move the ring

    def _pick_color(self, value: str) -> None:
        """"" = Auto: the environment's swatch is marked and the profile keeps no color of its own."""
        self._color = value
        shown = value or self._env_color()
        self._auto_btn.setChecked(not value)
        for v, b in self._swatches.items():
            b.setChecked(v == shown)
            b.update()

    @staticmethod
    def _spaced(form: QFormLayout) -> None:
        form.setHorizontalSpacing(theme.GAP_M)
        form.setVerticalSpacing(theme.GAP_M)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def _with_browse(self, edit: QLineEdit, group: list | None = None) -> QWidget:
        btn = QPushButton("Browse…")
        btn.clicked.connect(lambda: self._browse(edit, start=str(Path.home() / ".ssh") if edit is self.ssh_key else ""))
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.GAP_S)
        lay.addWidget(edit, 1)
        lay.addWidget(btn)
        (self._tls_widgets if group is None else group).append(btn)
        return w

    def _browse(self, edit: QLineEdit, start: str = "") -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose file", start)     # ~/.ssh is a dot folder: start in it for keys
        if path:
            edit.setText(path)

    # ---- view API used by the presenter -----------------------------------
    def set_title(self, text: str) -> None:
        self.setWindowTitle(text)

    def set_form(self, f: ServerForm) -> None:
        self.name.setText(f.name)
        self.host.setText(f.host)
        self.port.setText(f.port)
        self.db.setText(f.db)
        self.username.setText(f.username)
        self.password.setText(f.password)
        self.env.setCurrentText(f.env)
        self.preview_writes.setChecked(f.preview_writes)
        self._pick_color(f.color.upper() if f.color.upper() in self._swatches else f.color)
        self.connect_timeout.setText(f.connect_timeout)
        self.command_timeout.setText(f.command_timeout)
        self.tls.setChecked(f.tls)
        self.tls_ca.setText(f.tls_ca_file)
        self.tls_cert.setText(f.tls_cert_file)
        self.tls_key.setText(f.tls_key_file)
        self.tls_sni.setText(f.tls_server_name)
        self.tls_skip.setChecked(f.tls_skip_verify)
        self.resp.setCurrentText(f.resp)
        self.dangerous.setPlainText(f.dangerous)
        self.ssh.setChecked(f.ssh)
        self.ssh_host.setText(f.ssh_host)
        self.ssh_port.setText(f.ssh_port)
        self.ssh_user.setText(f.ssh_user)
        self.ssh_auth.setCurrentIndex(max(0, self.ssh_auth.findData(f.ssh_auth)))
        self.ssh_key.setText(f.ssh_key_path)
        self.ssh_secret.setText(f.ssh_secret)
        self.set_ssh_more(f.ssh_more)

    def get_form(self) -> ServerForm:
        return ServerForm(
            name=self.name.text(), host=self.host.text(), port=self.port.text(), db=self.db.text(),
            username=self.username.text(), password=self.password.text(), env=self.env.currentText(),
            preview_writes=self.preview_writes.isChecked(), color=self._color,
            connect_timeout=self.connect_timeout.text(), command_timeout=self.command_timeout.text(),
            tls=self.tls.isChecked(), tls_ca_file=self.tls_ca.text(), tls_cert_file=self.tls_cert.text(),
            tls_key_file=self.tls_key.text(), tls_server_name=self.tls_sni.text(),
            tls_skip_verify=self.tls_skip.isChecked(), resp=self.resp.currentText(),
            dangerous=self.dangerous.toPlainText(),
            ssh=self.ssh.isChecked(), ssh_host=self.ssh_host.text(), ssh_port=self.ssh_port.text(),
            ssh_user=self.ssh_user.text(), ssh_auth=self.ssh_auth.currentData() or "key",
            ssh_key_path=self.ssh_key.text(), ssh_secret=self.ssh_secret.text(),
            ssh_more=[r.get_hop() for r in self._hop_rows],
        )

    def set_password_placeholder(self, text: str) -> None:
        self.password.setPlaceholderText(text)

    def show_field_errors(self, errors: dict[str, str]) -> None:
        fields = dict(self._fields)
        for i, row in enumerate(self._hop_rows):
            fields.update({f"ssh_more.{i}.{k}": w for k, w in row.fields.items()})
        for key, widget in fields.items():
            widget.setProperty("invalid", key in errors)
            widget.setToolTip(errors.get(key, ""))
            _repolish(widget)

    def show_url_error(self, message: str) -> None:
        self.url_error.setText(message)

    def set_url(self, text: str) -> None:
        self.url.blockSignals(True)
        self.url.setText(text)
        self.url.blockSignals(False)

    def set_tls_fields_enabled(self, enabled: bool) -> None:
        for w in self._tls_widgets:
            w.setEnabled(enabled)

    def set_skip_verify_warning_visible(self, visible: bool) -> None:
        self.skip_warning.setVisible(visible)

    def set_ssh_fields_enabled(self, enabled: bool) -> None:
        for w in self._ssh_widgets:
            w.setEnabled(enabled)
        for row in self._hop_rows:
            row.setEnabled(enabled)

    def set_ssh_auth_fields(self, auth: str) -> None:
        self.ssh_key_label.setVisible(auth == "key")
        self.ssh_key_row.setVisible(auth == "key")
        self.ssh_secret_label.setVisible(auth != "agent")
        self.ssh_secret.setVisible(auth != "agent")
        self.ssh_secret_label.setText("Key passphrase" if auth == "key" else "Password")
        if auth == "key":
            self.ssh_secret.setToolTip("Only needed if the key file is protected by a passphrase. Saved in the keychain, never in a file.")
        elif auth == "password":
            self.ssh_secret.setToolTip("Saved in the keychain, never in a file. A key or the SSH agent is safer.")

    def set_ssh_more(self, hops: list[SshHopForm]) -> None:
        """Rebuild the jump-server rows. Rows are re-created, so what the user typed comes back from `hops`."""
        for row in self._hop_rows:
            self._hops_box.removeWidget(row)
            row.deleteLater()
        self._hop_rows = []
        for i, h in enumerate(hops):
            row = SshHopRow(i + 2)
            row.set_hop(h)
            row.show_auth(h.auth)
            row.remove.clicked.connect(lambda _=False, i=i: self.presenter.on_ssh_remove_hop_clicked(i))
            row.auth.currentIndexChanged.connect(
                lambda _i, i=i, row=row: self.presenter.on_ssh_more_auth_changed(i, row.auth.currentData()))
            row.setEnabled(self.ssh.isChecked())
            self._hops_box.addWidget(row)
            self._hop_rows.append(row)

    def set_ssh_more_auth_fields(self, index: int, auth: str) -> None:
        if 0 <= index < len(self._hop_rows):
            self._hop_rows[index].show_auth(auth)

    def set_ssh_add_enabled(self, enabled: bool) -> None:
        self.ssh_add.setEnabled(enabled)

    def set_ssh_secret_placeholder(self, text: str) -> None:
        self.ssh_secret.setPlaceholderText(text)

    def show_status(self, text: str, kind: str) -> None:
        self.status.setObjectName({"ok": "ok", "error": "error"}.get(kind, "muted"))
        _repolish(self.status)
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def set_busy(self, busy: bool) -> None:
        self.test_btn.setEnabled(not busy)
        self.save_btn.setEnabled(not busy)

    def close_dialog(self, accepted: bool) -> None:
        self.accept() if accepted else self.reject()
