"""Logic of the one-line prompt dialog (new key name, TTL text). No PySide. Calls its own view through a Protocol."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol


@dataclass(frozen=True)
class PromptSpec:
    title: str
    body: str
    label: str                                  # accessible name of the input
    initial: str = ""
    validate: Callable[[str], str] = lambda text: ""     # returns the problem, or "" when the text is usable
    ok_label: str = "Continue"


PromptHost = Callable[[PromptSpec, Callable[[str | None], None]], None]      # answer: the text, or None when cancelled


class PromptDialogView(Protocol):
    def set_content(self, title: str, body: str, label: str, initial: str, ok_label: str) -> None: ...
    def show_problem(self, text: str) -> None: ...            # "" clears
    def set_ok_enabled(self, enabled: bool) -> None: ...
    def close_dialog(self, accepted: bool) -> None: ...


class PromptDialogPresenter:
    def __init__(self, view: PromptDialogView, spec: PromptSpec, on_answer: Callable[[str], None]):
        self._view, self._spec, self._on_answer = view, spec, on_answer

    def on_opened(self) -> None:
        s = self._spec
        self._view.set_content(s.title, s.body, s.label, s.initial, s.ok_label)
        self.on_text_changed(s.initial)

    def on_text_changed(self, text: str) -> None:
        problem = self._spec.validate(text)
        self._view.show_problem(problem if text.strip() else "")
        self._view.set_ok_enabled(not problem)

    def on_ok(self, text: str) -> None:
        if self._spec.validate(text):
            return
        self._view.close_dialog(True)
        self._on_answer(text)

    def on_cancel(self) -> None:
        self._view.close_dialog(False)
