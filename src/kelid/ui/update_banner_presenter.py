"""Presenter for the update banner (ADR-0027). Shows a notice when a newer version exists; never downloads anything."""
from __future__ import annotations

from typing import Callable, Protocol

from kelid.domain.update_check import UpdateInfo, UpdateResult
from kelid.services.update_service import UpdateService


class UpdateBannerView(Protocol):
    def show_banner(self, text: str, urgent: bool) -> None: ...
    def hide_banner(self) -> None: ...


class UpdateBannerPresenter:
    def __init__(self, view: UpdateBannerView, service: UpdateService, run_async: Callable, open_url: Callable[[str], None]):
        self._view, self._service, self._run_async, self._open_url = view, service, run_async, open_url
        self._info: UpdateInfo | None = None

    def on_opened(self) -> None:
        self._view.hide_banner()

    def on_startup(self) -> None:
        """Automatic check once a day, only when the user opted in. With the default settings this makes no request."""
        if not self._service.is_due():
            return
        self._run_async(lambda: self._service.check(manual=False), self._finished)

    def _finished(self, result: object) -> None:
        if isinstance(result, Exception):          # a worker crash must never bother the user
            return
        self._service.record(result)
        if result.status == "available":
            self.show_available(result.info, manual=False)

    def show_available(self, info: UpdateInfo, manual: bool) -> None:
        """Called by the automatic check and by the Updates dialog. A skipped version stays hidden unless the user asked."""
        if not manual and info.version == self._service.settings().skipped_version:
            return
        self._info = info
        self._view.show_banner(f"Kelid {info.version} is available (you have {self._service.current_version}).", info.urgent)

    def on_release_notes(self) -> None:
        if self._info is not None:
            self._open_url(self._info.notes_url)

    def on_skip(self) -> None:
        if self._info is not None:
            self._service.skip(self._info.version)
        self.on_dismiss()

    def on_dismiss(self) -> None:
        self._info = None
        self._view.hide_banner()
