"""Per-server command preview (ADR-0024). Wraps a ConfirmHost for one profile. No Qt."""
from __future__ import annotations

from dataclasses import replace
from typing import Callable

from kelid.domain.profile import ConnectionProfile
from kelid.ui.confirm_dialog_presenter import ConfirmHost, ConfirmSpec


class PreviewPolicy:
    """Behaves like a ConfirmHost. Rules:
    - a typed confirmation (profile name) is kept only for destructive actions on a prod server, and is never skipped;
    - a decision dialog (overwrite, re-create) is always shown;
    - any other preview is shown while profile.preview_writes is on, with a checkbox that turns it off for this
      server (the profile is saved); when it is off the write goes ahead without a dialog."""

    def __init__(self, profile: ConnectionProfile, ask: ConfirmHost, save: Callable[[ConnectionProfile], None]):
        self._profile, self._ask, self._save = profile, ask, save

    def __call__(self, spec: ConfirmSpec, on_accepted: Callable[[], None]) -> None:
        if spec.expected is not None and not spec.destructive:
            spec = replace(spec, expected=None)
        if spec.decision or spec.expected is not None:
            self._ask(spec, on_accepted)
        elif not self._profile.preview_writes:
            on_accepted()
        else:
            self._ask(replace(spec, on_skip=self._turn_off), on_accepted)

    def _turn_off(self) -> None:
        self._profile.preview_writes = False
        self._save(self._profile)
