"""The one network call of the update check (ADR-0027): an HTTPS GET of a fixed static URL on GitHub.

No identifiers, no cookies, no query string, a generic User-Agent without the app version. Redirects stay on GitHub hosts
over HTTPS. The response is capped in size.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from urllib.parse import urlsplit

from kelid.domain.update_check import CHANNELS, MAX_ENVELOPE_BYTES

ALLOWED_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
MANIFEST_URLS = {
    "stable": "https://github.com/arefkebriaee/kelid/releases/latest/download/manifest-stable.json",
    "beta": "https://github.com/arefkebriaee/kelid/releases/download/channel-beta/manifest-beta.json",
}
assert set(MANIFEST_URLS) == set(CHANNELS)


class FetchError(Exception):
    pass


class NotPublished(FetchError):
    """The server answered 404: no release has published update information for this channel yet."""


def check_url(url: str) -> None:
    p = urlsplit(url)
    if p.scheme != "https" or (p.hostname or "") not in ALLOWED_HOSTS or p.username or p.password or p.port not in (None, 443):
        raise FetchError("address not allowed")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HttpsFetcher:
    def __init__(self, timeout: float = 10.0):
        self._timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler(), _Redirects())

    def fetch(self, url: str) -> bytes:
        try:
            check_url(url)
            req = urllib.request.Request(url, headers={"User-Agent": "Kelid-update-check", "Accept": "application/json"})
            with self._opener.open(req, timeout=self._timeout) as r:
                data = r.read(MAX_ENVELOPE_BYTES + 1)
        except FetchError:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise NotPublished("not found") from None
            raise FetchError(f"HTTP {exc.code}") from None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise FetchError(str(exc)) from None
        return data
