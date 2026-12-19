"""Qt view of the update banner: one line, three buttons. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget


class UpdateBannerView(QFrame):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setObjectName("updateBanner")
        self.label = QLabel(wordWrap=True)
        self.notes = QPushButton("Release notes")
        self.skip = QPushButton("Skip this version")
        self.close_btn = QPushButton("Dismiss")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 12, 6)
        row.addWidget(self.label, 1)
        for b in (self.notes, self.skip, self.close_btn):
            row.addWidget(b)
        self.notes.clicked.connect(lambda: self.presenter.on_release_notes())
        self.skip.clicked.connect(lambda: self.presenter.on_skip())
        self.close_btn.clicked.connect(lambda: self.presenter.on_dismiss())
        self.hide()

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def show_banner(self, text: str, urgent: bool) -> None:
        self.label.setText(text + ("  This version is no longer supported." if urgent else ""))
        self.show()

    def hide_banner(self) -> None:
        self.hide()
