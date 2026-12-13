"""Helpers that keep text read from a server inert: labels show it literally, tooltips never turn it into markup."""
from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QWidget


def plain_labels(root: QWidget) -> None:
    """Make every label under `root` show its text literally (Qt otherwise renders markup-looking text as HTML)."""
    for label in root.findChildren(QLabel):
        label.setTextFormat(Qt.TextFormat.PlainText)


def plain_tip(text: str) -> str:
    """A tooltip that shows `text` literally. Qt tooltips are rich text whenever they contain a tag, so the text is
    escaped and wrapped in one fixed span: what the user sees is the stored text, never interpreted markup."""
    return f"<span style='white-space:pre-wrap'>{html.escape(text)}</span>"
