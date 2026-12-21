"""Presenter for the Databases dialog: which databases of a server the sidebar shows. Never touches widgets."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol


@dataclass
class DbRow:
    db: int
    keys: int
    checked: bool          # shown in the sidebar
    enabled: bool          # False for the database in use: it is always shown
    label: str


class DatabasesDialogView(Protocol):
    def set_title(self, text: str) -> None: ...
    def set_rows(self, rows: list[DbRow]) -> None: ...
    def get_checked(self) -> list[int]: ...                      # database numbers whose box is ticked
    def set_all_checked(self, dbs: list[int]) -> None: ...       # tick exactly these, leave the rest unticked
    def close_dialog(self, accepted: bool) -> None: ...


def row_label(db: int, keys: int, in_use: bool) -> str:
    what = "empty" if keys == 0 else f"{keys:,} key" + ("" if keys == 1 else "s")
    return f"DB {db}   ·   {what}" + ("   (in use)" if in_use else "")


class DatabasesDialogPresenter:
    def __init__(self, view: DatabasesDialogView, server_name: str, databases: list[tuple[int, int]], current: int,
                 hidden: list[int], on_apply: Callable[[list[int]], None]):
        self._view = view
        self._name = server_name
        self._databases = databases
        self._current = current
        self._hidden = set(hidden)
        self._on_apply = on_apply

    def on_opened(self) -> None:
        self._view.set_title(f"Databases on {self._name}")
        self._view.set_rows([DbRow(d, n, d not in self._hidden or d == self._current, d != self._current,
                                   row_label(d, n, d == self._current)) for d, n in self._databases])

    def on_select_all(self) -> None:
        self._view.set_all_checked([d for d, _ in self._databases])

    def on_select_non_empty(self) -> None:
        self._view.set_all_checked([d for d, n in self._databases if n or d == self._current])

    def on_select_none(self) -> None:
        self._view.set_all_checked([self._current])

    def on_apply(self) -> None:
        listed = {d for d, _ in self._databases}
        shown = set(self._view.get_checked()) | {self._current}
        # keep hidden numbers the list could not show (past the 256 cap); only the listed ones follow the boxes
        hidden = sorted((self._hidden - listed) | (listed - shown))
        self._on_apply(hidden)
        self._view.close_dialog(True)

    def on_cancel(self) -> None:
        self._view.close_dialog(False)
