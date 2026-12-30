"""Presenter for the Settings window. Never touches widgets: only calls view methods."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from kelid.domain.settings import (FOLD_LEVEL_MAX, SCAN_COUNT_MAX, SCAN_COUNT_MIN, Settings, separator_problem)
from kelid.services.settings_store import LiveSettings


@dataclass
class KeyPageForm:
    separator: str
    last_part_only: bool
    max_fold_level: int     # 0 = unlimited
    scan_count: str         # as typed


class SettingsDialogView(Protocol):
    def set_fold_choices(self, choices: list[tuple[str, int]]) -> None: ...
    def set_key_page(self, form: KeyPageForm) -> None: ...
    def get_key_page(self) -> KeyPageForm: ...
    def show_problem(self, text: str) -> None: ...
    def close_dialog(self, accepted: bool) -> None: ...


def _form(s: Settings) -> KeyPageForm:
    return KeyPageForm(s.key_separator, s.last_part_only, s.max_fold_level, str(s.scan_count))


class SettingsDialogPresenter:
    def __init__(self, view: SettingsDialogView, settings: LiveSettings):
        self._view = view
        self._settings = settings

    def on_opened(self) -> None:
        self._view.set_fold_choices([("Unlimited", 0)] + [(str(n), n) for n in range(1, FOLD_LEVEL_MAX + 1)])
        self._view.set_key_page(_form(self._settings.current))
        self._view.show_problem("")

    def on_reset_page(self) -> None:
        """Back to the defaults on screen; nothing is stored until Save."""
        self._view.set_key_page(_form(Settings()))
        self._view.show_problem("")

    def on_save(self) -> None:
        form = self._view.get_key_page()
        problem = separator_problem(form.separator)
        text = form.scan_count.strip()
        count = int(text) if text.isascii() and text.isdigit() and len(text) <= 6 else 0
        if not problem and not SCAN_COUNT_MIN <= count <= SCAN_COUNT_MAX:
            problem = f"Keys per SCAN must be a number from {SCAN_COUNT_MIN:,} to {SCAN_COUNT_MAX:,}."
        if problem:
            self._view.show_problem(problem)
            return
        try:
            self._settings.update(replace(self._settings.current, key_separator=form.separator,
                                          last_part_only=form.last_part_only, max_fold_level=form.max_fold_level,
                                          scan_count=count))
        except OSError as exc:
            self._view.show_problem(f"Could not save the settings: {exc}")
            return
        self._view.close_dialog(True)

    def on_cancel(self) -> None:
        self._view.close_dialog(False)
