"""In-app update of an AppImage (ADR-0027 stage 2): download, verify, smoke-test, swap, keep the previous file.

Only an AppImage that Kelid itself runs from (`$APPIMAGE`) in a folder the user can write to is replaced. A `.deb`,
a source checkout or a read-only location get the notify-only banner. The new file takes the old file's name and place, so
launchers and desktop entries keep working; the previous version stays beside it as `<name>.prev`.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Protocol

from kelid.domain.update_check import UpdateAsset, UpdateInfo
from kelid.services.update_download import Cancelled, DownloadError

SPARE_BYTES = 64 * 1024 * 1024


class InstallError(Exception):
    """User-facing reason; the installed version is untouched."""


class Downloader(Protocol):
    def download(self, url: str, dest: Path, size: int, sha256: str, progress: Callable[[int, int], None],
                 cancelled: Callable[[], bool]) -> None: ...


@dataclass(frozen=True)
class InstallResult:
    version: str
    path: Path
    prev: Path


def detect_appimage(env: Mapping[str, str]) -> Path | None:
    """The AppImage file Kelid is running from, if it can be replaced in place."""
    raw = env.get("APPIMAGE")
    if not raw:
        return None
    p = Path(raw)
    if not (p.is_file() and p.suffix == ".AppImage" and os.access(p.parent, os.W_OK)):
        return None
    return p


def detect_deb_install(executable: str) -> bool:
    """True when Kelid runs from the .deb's folder (/opt/kelid), which only the system package manager may change."""
    try:
        return Path(executable).resolve().parent == Path("/opt/kelid")
    except OSError:
        return False


_LEAKED = ("APPDIR", "APPIMAGE", "ARGV0", "OWD", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "_MEIPASS2")


def restart_environment(env: Mapping[str, str]) -> dict[str, str]:
    """The environment for the relaunched app: the running AppImage's own runtime variables removed.

    Without this the new process inherits QT_PLUGIN_PATH, LD_LIBRARY_PATH and PyInstaller's `_PYI_*` pointing into the old
    AppImage's mount, which then stays mounted (and may be unmounted under the new process).
    """
    out = {k: v for k, v in env.items() if k not in _LEAKED and not k.startswith("_PYI_")}
    if "LD_LIBRARY_PATH_ORIG" in out:                    # PyInstaller kept the user's own value here
        out["LD_LIBRARY_PATH"] = out.pop("LD_LIBRARY_PATH_ORIG")
    else:
        out.pop("LD_LIBRARY_PATH", None)
    return out


def start_detached(path: Path, env: Mapping[str, str] | None = None) -> None:
    """Start `path` as its own session with a clean environment and no inherited file descriptors."""
    subprocess.Popen([str(path)], env=restart_environment(os.environ if env is None else env), close_fds=True,
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_smoke(path: Path, expected: str) -> None:
    """Start the new package once with --version: it must run and report the version the manifest promised."""
    env = {k: v for k, v in os.environ.items() if k not in ("APPIMAGE", "APPDIR", "ARGV0", "OWD")}
    try:
        r = subprocess.run([str(path), "--version"], capture_output=True, text=True, timeout=60, env=env)
    except (OSError, subprocess.SubprocessError):
        raise InstallError("The new version could not be started, so it was not installed.") from None
    if r.returncode != 0 or r.stdout.strip() != expected:
        raise InstallError("The new version did not report the expected version, so it was not installed.")


class UpdateInstaller:
    def __init__(self, target: Path | None, downloader: Downloader, health=None, smoke=run_smoke,
                 arch: str | None = None, free_bytes: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free):
        self._target, self._dl, self._health, self._smoke = target, downloader, health, smoke
        self._arch, self._free = arch or platform.machine(), free_bytes

    @property
    def available(self) -> bool:
        return self._target is not None

    def asset_for(self, info: UpdateInfo) -> UpdateAsset | None:
        if self._target is None:
            return None
        return next((a for a in info.assets if a.name.endswith(f"-{self._arch}.AppImage")), None)

    def install(self, info: UpdateInfo, asset: UpdateAsset, current: str, progress: Callable[[int, int], None],
                cancelled: Callable[[], bool]) -> InstallResult:
        target = self._target
        if target is None or not target.is_file() or not os.access(target.parent, os.W_OK):
            raise InstallError("This copy of Kelid cannot be replaced in place. Download the new version from the release page.")
        if self._free(target.parent) < asset.size + SPARE_BYTES:
            raise InstallError("There is not enough free disk space next to Kelid to download the update.")
        staging = target.with_name(f".{target.name}.update")
        staging.unlink(missing_ok=True)
        try:
            self._dl.download(asset.url, staging, asset.size, asset.sha256, progress, cancelled)
            os.chmod(staging, 0o755)
            self._smoke(staging, info.version)
            prev = target.with_name(target.name + ".prev")
            tmp_prev = target.with_name(f".{target.name}.prev.new")
            tmp_prev.unlink(missing_ok=True)
            try:
                os.link(target, tmp_prev)                    # the old file survives under its own name
            except OSError:
                shutil.copy2(target, tmp_prev)               # file systems without hard links
            os.replace(tmp_prev, prev)
            os.replace(staging, target)                       # one atomic step: the path is never missing or half written
            if self._health is not None:
                self._health.begin(current, info.version, target)
            return InstallResult(info.version, target, prev)
        except Cancelled:
            raise InstallError("The update was cancelled.") from None
        except DownloadError as exc:
            raise InstallError(str(exc)) from None
        except OSError as exc:
            raise InstallError(f"The update could not be written ({type(exc).__name__}).") from None
        finally:
            staging.unlink(missing_ok=True)
