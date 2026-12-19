"""Download one package from GitHub, checking it against the signed manifest as it arrives (ADR-0027 stage 2).

The URL must be on a GitHub host over HTTPS, every redirect is re-checked, the size must match exactly and the SHA-256
is computed while streaming. A wrong size or hash deletes the partial file.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from kelid.services.update_fetcher import FetchError, _Redirects, check_url

CHUNK = 256 * 1024


class DownloadError(Exception):
    """User-facing reason."""


class Cancelled(DownloadError):
    pass


class HttpsDownloader:
    def __init__(self, timeout: float = 30.0, opener=None):
        self._timeout = timeout
        self._opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler(), _Redirects())

    def download(self, url: str, dest: Path, size: int, sha256: str, progress: Callable[[int, int], None],
                 cancelled: Callable[[], bool]) -> None:
        created = False
        try:
            check_url(url)
            req = urllib.request.Request(url, headers={"User-Agent": "Kelid-update-check"})
            digest, done = hashlib.sha256(), 0
            with self._opener.open(req, timeout=self._timeout) as r, os.fdopen(
                    os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700), "wb") as out:
                created = True                         # from here on the file is ours to clean up
                while True:
                    if cancelled():
                        raise Cancelled("The update was cancelled.")
                    chunk = r.read(CHUNK)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > size:
                        raise DownloadError("The downloaded package is larger than the signed size.")
                    digest.update(chunk)
                    out.write(chunk)
                    progress(done, size)
            if done != size:
                raise DownloadError("The downloaded package is incomplete.")
            if not hmac.compare_digest(digest.hexdigest(), sha256):
                raise DownloadError("The downloaded package does not match its signed checksum.")
        except DownloadError:
            if created:
                dest.unlink(missing_ok=True)
            raise
        except (FetchError, urllib.error.URLError, OSError, ValueError) as exc:
            if created:
                dest.unlink(missing_ok=True)
            raise DownloadError(f"The download failed ({type(exc).__name__}).") from None
        except BaseException:
            if created:
                dest.unlink(missing_ok=True)
            raise
