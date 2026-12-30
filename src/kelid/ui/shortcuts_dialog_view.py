"""Qt view of the keyboard shortcut window. Only gets/sets widgets and forwards events. Esc closes it."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from kelid.ui import theme
from kelid.ui.safe_text import plain_labels


class ShortcutsDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setModal(True)
        self.setWindowTitle("Keyboard shortcuts")
        self.setMinimumSize(*theme.MIN_SHORTCUTS_DIALOG)

        body = QWidget()
        self.cards = QVBoxLayout(body)               # one card per area, like the panels of the main window
        self.cards.setContentsMargins(0, 0, theme.GAP_S, 0)
        self.cards.setSpacing(theme.GAP_M)
        self.scroll = QScrollArea(objectName="formScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(body)

        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(lambda: self.presenter.on_close())
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(self.close_btn)
        col = QVBoxLayout(self)
        col.setContentsMargins(theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL)
        col.setSpacing(theme.GAP_M)
        col.addWidget(self.scroll, 1)
        col.addLayout(foot)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def set_groups(self, groups: list[tuple[str, list[tuple[str, str]]]]) -> None:
        key_labels = []
        for area, rows in groups:
            card = QFrame(objectName="card")
            grid = QGridLayout(card)
            grid.setContentsMargins(theme.MARGIN_PANEL, theme.GAP_M, theme.MARGIN_PANEL, theme.GAP_M)
            grid.setHorizontalSpacing(theme.GAP_L)
            grid.setVerticalSpacing(theme.GAP_S)
            grid.setColumnStretch(1, 1)
            grid.addWidget(QLabel(area, objectName="valueName"), 0, 0, 1, 2)
            for line, (keys, text) in enumerate(rows, 1):
                key_labels.append(QLabel(keys, objectName="muted"))
                grid.addWidget(key_labels[-1], line, 0, Qt.AlignmentFlag.AlignTop)
                grid.addWidget(QLabel(text, wordWrap=True), line, 1)
            self.cards.addWidget(card)
        self.cards.addStretch(1)
        for label in key_labels:                     # one key column across the cards
            label.ensurePolished()
        width = max((label.sizeHint().width() for label in key_labels), default=0)
        for label in key_labels:
            label.setFixedWidth(width)
        plain_labels(self)

    def close_dialog(self) -> None:
        self.reject()
