"""Presenter for the conflict dialog: the value changed since it was loaded (FR-STR-004). No widgets here."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from kelid.domain.edit_codec import show_bytes

SHOWN = 20_000


@dataclass(frozen=True)
class ConflictSpec:
    key: str                 # display form of the key
    loaded: bytes
    current: bytes
    mine: bytes


# ask(spec, on_choice): on_choice gets "reload" | "overwrite" | "cancel"
ConflictHost = Callable[[ConflictSpec, Callable[[str], None]], None]


class ConflictDialogView(Protocol):
    def set_content(self, key: str, loaded: str, current: str, mine: str) -> None: ...
    def close_dialog(self, choice: str) -> None: ...


def _show(b: bytes) -> str:
    s = show_bytes(b[:SHOWN])
    return s + (f"\n… ({len(b) - SHOWN} more bytes)" if len(b) > SHOWN else "")


class ConflictDialogPresenter:
    def __init__(self, view: ConflictDialogView, spec: ConflictSpec, on_choice: Callable[[str], None]):
        self._view, self._spec, self._on_choice = view, spec, on_choice

    def on_opened(self) -> None:
        s = self._spec
        self._view.set_content(s.key, _show(s.loaded), _show(s.current), _show(s.mine))

    def on_choose(self, choice: str) -> None:
        if choice not in ("reload", "overwrite", "cancel"):
            return
        self._view.close_dialog(choice)
        self._on_choice(choice)
