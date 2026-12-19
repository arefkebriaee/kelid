"""Presenter for the Updates dialog: the opt-in switch, the channel and "Check now" (ADR-0027). Never touches widgets."""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Protocol

from kelid.domain.update_check import UpdateInfo, UpdateResult
from kelid.services.update_service import UpdateService

DISCLOSURE = (
    "When this is on, Kelid asks github.com for a small signed file at most once a day, and when you press Check now. "
    "Nothing identifying is sent: no install ID, no system details, no version number and no server information. "
    "GitHub can see your IP address, as with any web request. Kelid never downloads or installs anything until you click: "
    "if a newer version exists it shows a notice, and on an AppImage you can choose Update now, which downloads the package "
    "from GitHub, checks it and keeps the previous version. Everything is checked against a key built into the app. "
    "The default is off, and nothing is contacted until you turn it on or press Check now.")
BETA_WARNING = "Beta versions are pre-releases and may have bugs. Use them only if you accept that. Switch to the beta channel?"


class UpdateDialogView(Protocol):
    def show_settings(self, enabled: bool, channel: str, can_check: bool) -> None: ...
    def show_status(self, text: str) -> None: ...
    def show_disclosure(self, text: str) -> None: ...
    def set_busy(self, busy: bool) -> None: ...
    def confirm(self, title: str, text: str) -> bool: ...


def _ago(ts: float) -> str:
    return "never" if not ts else datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


class UpdateDialogPresenter:
    def __init__(self, view: UpdateDialogView, service: UpdateService, run_async: Callable,
                 on_available: Callable[[UpdateInfo, bool], None]):
        self._view, self._service, self._run_async, self._on_available = view, service, run_async, on_available

    def on_opened(self) -> None:
        s = self._service.settings()
        self._view.show_disclosure(DISCLOSURE)
        self._view.show_settings(s.enabled, s.channel, self._service.configured)
        v = f"Current version: Kelid {self._service.current_version}."
        self._view.show_status(f"{v} Last checked: {_ago(s.last_check)}." if self._service.configured else
                               f"{v} This build has no update keys yet, so Check now is unavailable. Your choices are saved for when it has.")

    def on_enabled_changed(self, enabled: bool) -> None:
        self._service.set_enabled(enabled)

    def on_channel_changed(self, channel: str) -> None:
        if channel == "beta" and self._service.settings().channel != "beta" and not self._view.confirm("Beta channel", BETA_WARNING):
            self._view.show_settings(self._service.settings().enabled, self._service.settings().channel, self._service.configured)
            return
        self._service.set_channel(channel)

    def on_check_now(self) -> None:
        self._view.set_busy(True)
        self._view.show_status("Checking…")
        self._run_async(lambda: self._service.check(manual=True), self._finished)

    def _finished(self, result: object) -> None:
        self._view.set_busy(False)
        if isinstance(result, Exception):
            self._view.show_status("The check failed unexpectedly.")
            return
        self._service.record(result)
        if result.status == "available":
            self._view.show_status(f"Kelid {result.info.version} is available. See the notice in the main window.")
            self._on_available(result.info, True)
        elif result.status == "up_to_date":
            self._view.show_status(f"Kelid {self._service.current_version} is up to date.")
        else:
            self._view.show_status(result.reason or "The check did not finish.")
