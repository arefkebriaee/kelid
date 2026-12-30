"""settings.json next to profiles.json, and the live settings open windows follow (FR-PREF-001, -002)."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Callable

from kelid.domain.settings import Settings

VERSION = 1


class SettingsError(OSError):
    """The settings cannot be saved."""


class SettingsStore:
    def __init__(self, path: Path | None):
        self.path = path
        self._newer = False

    def load(self) -> tuple[Settings, str]:
        """(settings, notice for the user or ""). Never raises: a bad file means defaults."""
        if self.path is None or not self.path.exists():
            return Settings(), ""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            version = data["version"]
            if type(version) is not int:
                raise ValueError("version")
        except OSError as exc:
            return Settings(), f"Could not read the settings, so the defaults are used: {exc}"
        except (ValueError, KeyError, TypeError, RecursionError):
            return Settings(), self._set_aside()
        if version > VERSION:
            self._newer = True
            return Settings(), (f"{self.path} was written by a newer Kelid, so the defaults are used and the file "
                                "is left as it is.")
        return Settings.from_dict(data), ""

    def _set_aside(self) -> str:
        bad = self.path.with_name(self.path.name + ".bad")
        try:
            os.replace(self.path, bad)
        except OSError:
            return "The settings file is damaged, so the defaults are used."
        return f"The settings file is damaged, so the defaults are used. It was kept as {bad}."

    def save(self, settings: Settings) -> None:
        if self._newer:
            raise SettingsError(f"{self.path} was written by a newer Kelid. Update Kelid to change settings.")
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": VERSION, **settings.to_dict()}, fh, indent=2)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


class LiveSettings:
    """The current settings. `update` saves first, then tells every subscriber."""

    def __init__(self, store: SettingsStore | None = None):
        self._store = store or SettingsStore(None)
        self.current, self.notice = self._store.load()
        self._listeners: list[Callable[[Settings], None]] = []

    def subscribe(self, listener: Callable[[Settings], None]) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    def update(self, settings: Settings) -> None:
        if settings == self.current:
            return
        self._store.save(settings)
        self.current = settings
        for listener in list(self._listeners):
            listener(settings)
