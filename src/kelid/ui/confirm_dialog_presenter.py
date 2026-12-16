"""Presenter for the review / confirm dialog: shows what will happen and, when asked, makes the user type
a name before the confirm button works (SAFE-004, -005, -006). Never touches widgets."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol


@dataclass(frozen=True)
class ConfirmSpec:
    title: str
    body: str
    commands: tuple[str, ...] = ()       # exact commands, already escaped and masked for display
    expected: str | None = None          # typed confirmation (prod): the text that must be typed exactly
    ok_label: str = "Confirm"
    destructive: bool = False
    decision: bool = False               # a question about what to do, not a preview: never skipped (ADR-0024)
    on_skip: Callable[[], None] | None = None   # set: offer "do not show again for this server"; called when ticked and confirmed
    option: str = ""                     # set: a tick box with this label; on_option(ticked) runs before the write goes ahead
    on_option: Callable[[bool], None] | None = None


# ask(spec, on_accepted): shows the dialog, calls on_accepted only if the user confirms
ConfirmHost = Callable[[ConfirmSpec, Callable[[], None]], None]


class ConfirmDialogView(Protocol):
    def set_content(self, title: str, body: str, commands: list[str], ok_label: str, destructive: bool) -> None: ...
    def set_skip_option(self, label: str) -> None: ...        # "" hides the checkbox
    def set_option(self, label: str) -> None: ...             # "" hides the option checkbox
    def set_typed_prompt(self, prompt: str) -> None: ...      # "" hides the typed-confirmation field
    def set_ok_enabled(self, enabled: bool) -> None: ...
    def close_dialog(self, accepted: bool) -> None: ...


class ConfirmDialogPresenter:
    def __init__(self, view: ConfirmDialogView, spec: ConfirmSpec, on_accepted: Callable[[], None]):
        self._view, self._spec, self._on_accepted = view, spec, on_accepted

    def on_opened(self) -> None:
        s = self._spec
        self._view.set_content(s.title, s.body, list(s.commands), s.ok_label, s.destructive)
        self._view.set_skip_option("Do not show this preview again for this server" if s.on_skip else "")
        self._view.set_option(s.option if s.on_option else "")
        self._view.set_typed_prompt(f'Type "{s.expected}" to confirm' if s.expected is not None else "")
        self._view.set_ok_enabled(s.expected is None)

    def on_typed(self, text: str) -> None:
        self._view.set_ok_enabled(self._spec.expected is None or text == self._spec.expected)

    def on_ok(self, typed: str = "", skip: bool = False, option: bool = False) -> None:
        if self._spec.expected is not None and typed != self._spec.expected:
            return                                           # never accepts without the exact text
        self._view.close_dialog(True)
        if skip and self._spec.on_skip:
            self._spec.on_skip()
        if self._spec.on_option:
            self._spec.on_option(option)
        self._on_accepted()

    def on_cancel(self) -> None:
        self._view.close_dialog(False)
