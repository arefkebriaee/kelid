"""Presenter for the Settings window. Never touches widgets: only calls view methods."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from kelid.domain.settings import (FOLD_LEVEL_MAX, FONT_SIZE_MAX, FONT_SIZE_MIN, HISTORY_MAX, HISTORY_MIN, ROWS_MAX,
                                   ROWS_MIN, SCAN_COUNT_MAX, SCAN_COUNT_MIN, Settings, separator_problem)
from kelid.services.settings_store import LiveSettings


@dataclass
class SettingsForm:
    rows_per_page: str              # numbers as typed
    history_size: str
    separator: str
    last_part_only: bool
    max_fold_level: int             # 0 = unlimited
    scan_count: str
    font: str                       # "" = the system monospace font
    font_size: str
    json_view: bool
    decode_escapes: bool


PAGES = {"general": ("rows_per_page", "history_size"),
         "keys": ("separator", "last_part_only", "max_fold_level", "scan_count"),
         "editor": ("font", "font_size", "json_view", "decode_escapes")}


class SettingsDialogView(Protocol):
    def set_fold_choices(self, choices: list[tuple[str, int]]) -> None: ...
    def set_form(self, form: SettingsForm) -> None: ...
    def get_form(self) -> SettingsForm: ...
    def current_page(self) -> str: ...            # a key of PAGES
    def show_page(self, page: str) -> None: ...
    def show_problem(self, text: str) -> None: ...
    def close_dialog(self, accepted: bool) -> None: ...


def _form(s: Settings) -> SettingsForm:
    return SettingsForm(str(s.rows_per_page), str(s.history_size), s.key_separator, s.last_part_only, s.max_fold_level,
                        str(s.scan_count), s.value_font, str(s.value_font_size), s.json_view, s.decode_escapes)


def _number(text: str) -> int:
    text = text.strip()
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 6 else -1


class SettingsDialogPresenter:
    def __init__(self, view: SettingsDialogView, settings: LiveSettings):
        self._view = view
        self._settings = settings

    def on_opened(self) -> None:
        self._view.set_fold_choices([("Unlimited", 0)] + [(str(n), n) for n in range(1, FOLD_LEVEL_MAX + 1)])
        self._view.set_form(_form(self._settings.current))
        self._view.show_problem("")

    def on_reset_page(self) -> None:
        """The defaults of the page in front, on screen only: nothing is stored until Save."""
        defaults = _form(Settings())
        fields = {name: getattr(defaults, name) for name in PAGES[self._view.current_page()]}
        self._view.set_form(replace(self._view.get_form(), **fields))
        self._view.show_problem("")

    def on_save(self) -> None:
        form = self._view.get_form()
        rows, history = _number(form.rows_per_page), _number(form.history_size)
        count, size = _number(form.scan_count), _number(form.font_size)
        checks = [("general", ROWS_MIN <= rows <= ROWS_MAX,
                   f"Rows per page must be a number from {ROWS_MIN:,} to {ROWS_MAX:,}."),
                  ("general", HISTORY_MIN <= history <= HISTORY_MAX,
                   f"History size must be a number from {HISTORY_MIN:,} to {HISTORY_MAX:,}."),
                  ("keys", not separator_problem(form.separator), separator_problem(form.separator)),
                  ("keys", SCAN_COUNT_MIN <= count <= SCAN_COUNT_MAX,
                   f"Keys per SCAN must be a number from {SCAN_COUNT_MIN:,} to {SCAN_COUNT_MAX:,}."),
                  ("editor", FONT_SIZE_MIN <= size <= FONT_SIZE_MAX,
                   f"Font size must be a number from {FONT_SIZE_MIN} to {FONT_SIZE_MAX}.")]
        for page, ok, problem in checks:
            if not ok:
                self._view.show_page(page)
                self._view.show_problem(problem)
                return
        try:
            self._settings.update(replace(self._settings.current, rows_per_page=rows, history_size=history,
                                          key_separator=form.separator, last_part_only=form.last_part_only,
                                          max_fold_level=form.max_fold_level, scan_count=count, value_font=form.font,
                                          value_font_size=size, json_view=form.json_view,
                                          decode_escapes=form.decode_escapes))
        except OSError as exc:
            self._view.show_problem(f"Could not save the settings: {exc}")
            return
        self._view.close_dialog(True)

    def on_cancel(self) -> None:
        self._view.close_dialog(False)
