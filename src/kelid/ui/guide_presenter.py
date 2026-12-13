"""Presenter for the user guide dialog. Never touches widgets: only calls view methods."""
from __future__ import annotations

from typing import Protocol

from kelid.ui.guide_content import TOPICS


class GuideView(Protocol):
    def set_topics(self, titles: list[str]) -> None: ...
    def select_topic(self, index: int) -> None: ...
    def show_topic(self, title: str, html: str) -> None: ...


class GuidePresenter:
    def __init__(self, view: GuideView, topics: list[tuple[str, str]] | None = None):
        self._view = view
        self._topics = topics if topics is not None else TOPICS

    def on_opened(self) -> None:
        self._view.set_topics([t for t, _ in self._topics])
        self.on_topic_selected(0)
        self._view.select_topic(0)

    def on_topic_selected(self, index: int) -> None:
        if 0 <= index < len(self._topics):
            title, html = self._topics[index]
            self._view.show_topic(title, html)
