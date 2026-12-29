"""Presenter for the update banner (ADR-0027). Shows a notice when a newer version exists; on an AppImage it can also install it.

Install flow: Update now > download with progress and Cancel > verified, smoke-tested and swapped in > "Restart now / Later".
Never restarts by itself: the user confirms, and is warned that open connections close.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable, Protocol

from kelid.domain.update_check import UpdateInfo
from kelid.services.update_install import InstallError, InstallResult
from kelid.services.update_service import UpdateService


# For a .deb from the Kelid apt repository. Kelid only copies it: installing needs root, so the user runs it.
APT_UPDATE_COMMAND = "sudo apt update && sudo apt install --only-upgrade kelid"


class UpdateBannerView(Protocol):
    def show_banner(self, text: str, urgent: bool, can_install: bool, command: str = "") -> None: ...
    def copy_command(self, command: str) -> None: ...       # to the clipboard, and say so
    def show_progress(self, text: str) -> None: ...          # downloading: label + Cancel only
    def show_ready(self, text: str) -> None: ...             # installed: Restart now / Later
    def show_error(self, text: str, can_retry: bool) -> None: ...
    def hide_banner(self) -> None: ...
    def confirm(self, title: str, text: str) -> bool: ...


class InstallerPort(Protocol):
    def asset_for(self, info: UpdateInfo): ...
    def install(self, info: UpdateInfo, asset, current: str, progress: Callable[[int, int], None],
                cancelled: Callable[[], bool]) -> InstallResult: ...


def _mb(n: int) -> str:
    return f"{n / 1_048_576:.0f} MB"


class UpdateBannerPresenter:
    def __init__(self, view: UpdateBannerView, service: UpdateService, run_async: Callable, open_url: Callable[[str], None],
                 installer: InstallerPort | None = None, post_ui: Callable[[Callable[[], None]], None] = lambda fn: fn(),
                 restart: Callable[[Path], None] = lambda p: None, deb_install: bool = False):
        self._view, self._service, self._run_async, self._open_url = view, service, run_async, open_url
        self._installer, self._post_ui, self._restart = installer, post_ui, restart
        self._deb_install = deb_install
        self._info: UpdateInfo | None = None
        self._cancel = threading.Event()
        self._busy = False
        self._installed: InstallResult | None = None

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

    def show_notice(self, text: str) -> None:
        self._view.show_error(text, False)

    def show_available(self, info: UpdateInfo, manual: bool) -> None:
        """Called by the automatic check and by the Updates dialog. A skipped version stays hidden unless the user asked."""
        if self._busy or self._installed is not None:
            return
        if not manual and info.version == self._service.settings().skipped_version:
            return
        self._info = info
        can = self._installer is not None and self._installer.asset_for(info) is not None
        text = f"Kelid {info.version} is available (you have {self._service.current_version})."
        if self._deb_install:                                    # a .deb is changed by the package manager, never by Kelid
            text += " This copy was installed from a .deb: update it with apt, or install the new .deb from the release page."
        self._view.show_banner(text, info.urgent, can, APT_UPDATE_COMMAND if self._deb_install else "")

    def on_copy_command(self) -> None:
        if self._deb_install and self._info is not None:
            self._view.copy_command(APT_UPDATE_COMMAND)

    def on_release_notes(self) -> None:
        if self._info is not None:
            self._open_url(self._info.notes_url)

    def on_skip(self) -> None:
        if self._info is not None:
            self._service.skip(self._info.version)
        self.on_dismiss()

    def on_dismiss(self) -> None:
        if self._busy:
            return
        self._info = None
        self._view.hide_banner()

    # ---- install -------------------------------------------------------------------------------------------------
    def on_update_now(self) -> None:
        info = self._info
        asset = self._installer.asset_for(info) if (self._installer is not None and info is not None) else None
        if info is None or asset is None or self._busy:
            return
        self._busy = True
        self._cancel.clear()
        self._view.show_progress(f"Downloading Kelid {info.version}… 0 of {_mb(asset.size)}")
        last = [-1]

        def progress(done: int, total: int) -> None:             # worker thread: hop to the UI thread, at most once per percent
            pct = done * 100 // total if total else 0
            if pct != last[0]:
                last[0] = pct
                self._post_ui(lambda: self._busy and self._view.show_progress(
                    f"Downloading Kelid {info.version}… {_mb(done)} of {_mb(total)} ({pct}%)"))

        self._run_async(lambda: self._installer.install(info, asset, self._service.current_version, progress, self._cancel.is_set),
                        self._installed_done)

    def on_cancel(self) -> None:
        self._cancel.set()

    def _installed_done(self, result: object) -> None:
        self._busy = False
        if isinstance(result, InstallError):
            self._view.show_error(f"{result} The installed version was not changed.", self._info is not None)
        elif isinstance(result, Exception):
            self._view.show_error("The update failed unexpectedly. The installed version was not changed.", self._info is not None)
        else:
            self._installed = result
            self._view.show_ready(f"Kelid {result.version} is installed. Restart to use it; the previous version is kept as {result.prev.name}.")

    def on_retry(self) -> None:
        if self._info is not None:
            self.show_available(self._info, manual=True)

    def on_restart(self) -> None:
        if self._installed is None:
            return
        if self._view.confirm("Restart Kelid", "Kelid will close and open again on the new version. Open server connections "
                                               "will be closed; nothing unsaved is kept. Restart now?"):
            self._restart(self._installed.path)

    def on_later(self) -> None:
        self._view.hide_banner()
