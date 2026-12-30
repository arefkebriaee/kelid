"""Presenter for the keyboard shortcut window. Never touches widgets: only calls view methods."""
from __future__ import annotations

from typing import Protocol

from kelid.ui.shortcuts_content import GROUPS, keys_text


class ShortcutsView(Protocol):
    def set_groups(self, groups: list[tuple[str, list[tuple[str, str]]]]) -> None: ...
    def close_dialog(self) -> None: ...


class ShortcutsDialogPresenter:
    def __init__(self, view: ShortcutsView):
        self._view = view
        view.set_groups([(area, [(keys_text(k), text) for k, text in rows]) for area, rows in GROUPS])

    def on_close(self) -> None:
        self._view.close_dialog()
