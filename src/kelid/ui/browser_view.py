"""Qt view of a server's key browser panel (embedded in the main window). Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from kelid.ui.keytree.widget import KeyTreeWidget


class BrowserView(QWidget):
    def __init__(self):
        super().__init__()
        self.presenter = None

        self.stripe = QFrame()
        self.stripe.setFixedHeight(4)
        self.pill = QLabel()
        self.pill.setContentsMargins(10, 2, 10, 2)
        self.server = QLabel()
        self.state = QLabel(objectName="muted")
        self.pattern = QLineEdit(placeholderText="Match pattern, e.g. user:*  (Enter to scan)")
        self.scan_btn = QPushButton("Scan")
        self.stop_btn = QPushButton("Stop")
        self.warn = QLabel("TLS verification is off for this server", objectName="warn")

        top = QHBoxLayout()
        top.addWidget(self.pill)
        top.addWidget(self.server)
        top.addStretch(1)
        top.addWidget(self.state)
        bar = QHBoxLayout()
        bar.addWidget(self.pattern, 1)
        bar.addWidget(self.scan_btn)
        bar.addWidget(self.stop_btn)

        self.keys = KeyTreeWidget()
        self.error = QLabel(wordWrap=True, objectName="error")
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.retry_btn = QPushButton("Retry")
        err_box = QVBoxLayout()
        err_box.addStretch(1)
        err_box.addWidget(self.error, alignment=Qt.AlignmentFlag.AlignCenter)
        err_box.addWidget(self.retry_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        err_box.addStretch(1)
        err_page = QWidget()
        err_page.setLayout(err_box)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.keys)
        self.stack.addWidget(err_page)

        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(12, 8, 12, 0)
        col.addLayout(top)
        col.addWidget(self.warn)
        col.addLayout(bar)
        col.addWidget(self.stack, 1)
        self.info_label = QLabel()
        self.progress_label = QLabel()
        self.selected_label = QLabel()
        ro = QLabel("READ-ONLY")
        ro.setObjectName("muted")
        foot = QHBoxLayout()
        foot.setContentsMargins(12, 4, 12, 4)
        foot.setSpacing(16)
        foot.addWidget(ro)
        foot.addWidget(self.info_label)
        foot.addWidget(self.progress_label)
        foot.addStretch(1)
        foot.addWidget(self.selected_label)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.stripe)
        outer.addWidget(body, 1)
        outer.addLayout(foot)

        self.scan_btn.clicked.connect(lambda: self.presenter.on_scan_clicked(self.pattern.text()))
        self.pattern.returnPressed.connect(lambda: self.presenter.on_scan_clicked(self.pattern.text()))
        self.stop_btn.clicked.connect(lambda: self.presenter.on_stop_clicked())
        self.retry_btn.clicked.connect(lambda: self.presenter.on_retry_clicked())
        self.keys.key_selected.connect(lambda k, t, ttl: self.presenter.on_key_selected(k, t, ttl))
        self.keys.folder_selected.connect(lambda n: self.presenter.on_folder_selected(n))

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    # ---- view API used by the presenter -----------------------------------
    def set_identity(self, name: str, env: str, color: str, address: str, tls_unverified: bool) -> None:
        self.stripe.setStyleSheet(f"background: {color};")
        self.pill.setText(env.upper())
        self.pill.setStyleSheet(f"background: {color}; color: #FFFFFF; border-radius: 9px; font-weight: bold;")
        self.server.setText(f"<b>{name}</b>  <span style='color:#9AA1B2'>{address}</span>")
        self.warn.setVisible(tls_unverified)

    def set_connection_state(self, state: str, text: str) -> None:
        self.state.setText(text)
        self.stack.setCurrentIndex(1 if state == "failed" else 0)
        self.retry_btn.setVisible(state == "failed")

    def show_connect_error(self, headline: str, detail: str) -> None:
        self.error.setText(f"{headline}\n\nServer said: {detail}")

    def set_server_info(self, text: str) -> None:
        self.info_label.setText(text)

    def set_controls(self, can_scan: bool, can_stop: bool) -> None:
        self.scan_btn.setEnabled(can_scan)
        self.pattern.setEnabled(can_scan)
        self.stop_btn.setEnabled(can_stop)

    def reset_keys(self) -> None:
        self.keys.clear_keys()
        self.selected_label.clear()
        self.progress_label.clear()

    def add_keys(self, keys: list[bytes], types: list[str], ttls: list[int]) -> None:
        self.keys.add_keys(keys, types, ttls)

    def finish_keys(self) -> bool:
        return self.keys.finish()

    def show_progress(self, loaded: int, dbsize: int | None, scanning: bool, note: str) -> None:
        total = f" of ~{dbsize:,}" if dbsize is not None and not note else ""
        head = "Scanning" if scanning else "Loaded"
        self.progress_label.setText(f"{head} {loaded:,} keys{total}" + (f"  -  {note}" if note else ""))

    def show_scan_error(self, text: str) -> None:
        self.progress_label.setText(text)

    def show_selected(self, text: str) -> None:
        self.selected_label.setText(text)
