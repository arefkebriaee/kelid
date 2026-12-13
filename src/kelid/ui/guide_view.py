"""Qt view of the user guide dialog. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QListWidget, QTextBrowser, QWidget

from kelid.ui import theme


class GuideView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setWindowTitle("Kelid User Guide")
        self.resize(900, 600)
        self.setMinimumSize(*theme.MIN_GUIDE_DIALOG)
        self.topics = QListWidget()
        self.topics.setMinimumWidth(200)
        self.topics.setMaximumWidth(280)
        self.topics.setObjectName("sidebar")
        self.page = QTextBrowser()
        self.page.setOpenExternalLinks(False)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.topics)
        row.addWidget(self.page, 1)
        self.topics.currentRowChanged.connect(lambda i: self.presenter.on_topic_selected(i))

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def set_topics(self, titles: list[str]) -> None:
        self.topics.blockSignals(True)
        self.topics.clear()
        self.topics.addItems(titles)
        self.topics.blockSignals(False)

    def select_topic(self, index: int) -> None:
        self.topics.blockSignals(True)
        self.topics.setCurrentRow(index)
        self.topics.blockSignals(False)

    def show_topic(self, title: str, html: str) -> None:
        self.page.setHtml(
            "<style>body{color:#E8EAF0;} h2{color:#A5ABFF;} h3{color:#E8EAF0;margin-top:14px;}"
            "code{background:#0F1219;color:#F5B544;} td{vertical-align:top;}</style>" + html)
