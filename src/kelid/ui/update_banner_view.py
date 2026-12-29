"""Qt view of the update banner: one line and a few buttons that change with the state. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QWidget


class UpdateBannerView(QFrame):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setObjectName("updateBanner")
        self.label = QLabel(wordWrap=True)
        self.install = QPushButton("Update now", objectName="primary")
        self.copy = QPushButton("Copy update command")
        self.notes = QPushButton("Release notes")
        self.skip = QPushButton("Skip this version")
        self.close_btn = QPushButton("Dismiss")
        self.cancel = QPushButton("Cancel")
        self.restart = QPushButton("Restart now", objectName="primary")
        self.later = QPushButton("Later")
        self.retry = QPushButton("Try again")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 12, 6)
        row.addWidget(self.label, 1)
        self._buttons = (self.install, self.retry, self.restart, self.copy, self.notes, self.skip, self.cancel, self.later, self.close_btn)
        for b in self._buttons:
            row.addWidget(b)
        self.install.clicked.connect(lambda: self.presenter.on_update_now())
        self.copy.clicked.connect(lambda: self.presenter.on_copy_command())
        self.notes.clicked.connect(lambda: self.presenter.on_release_notes())
        self.skip.clicked.connect(lambda: self.presenter.on_skip())
        self.close_btn.clicked.connect(lambda: self.presenter.on_dismiss())
        self.cancel.clicked.connect(lambda: self.presenter.on_cancel())
        self.restart.clicked.connect(lambda: self.presenter.on_restart())
        self.later.clicked.connect(lambda: self.presenter.on_later())
        self.retry.clicked.connect(lambda: self.presenter.on_retry())
        self.hide()

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def _only(self, *shown: QPushButton) -> None:
        for b in self._buttons:
            b.setVisible(b in shown)

    def show_banner(self, text: str, urgent: bool, can_install: bool, command: str = "") -> None:
        self.label.setText(text + ("  This version is no longer supported." if urgent else ""))
        self.copy.setText("Copy update command")
        self.copy.setToolTip(command)
        self._only(*((self.install,) if can_install else ()), *((self.copy,) if command else ()), self.notes, self.skip, self.close_btn)
        self.show()

    def show_progress(self, text: str) -> None:
        self.label.setText(text)
        self._only(self.cancel)
        self.show()

    def show_ready(self, text: str) -> None:
        self.label.setText(text)
        self._only(self.restart, self.later)
        self.show()

    def show_error(self, text: str, can_retry: bool) -> None:
        self.label.setText(text)
        self._only(*((self.retry,) if can_retry else ()), self.notes, self.close_btn)
        self.show()

    def copy_command(self, command: str) -> None:
        QApplication.clipboard().setText(command)
        self.copy.setText("Copied")

    def hide_banner(self) -> None:
        self.hide()

    def confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.StandardButton.Yes
