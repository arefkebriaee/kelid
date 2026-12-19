"""Opt-in, notify-only update check (ADR-0027). `check` is safe to run on a worker thread: it only reads settings.

Bookkeeping (last check, highest sequence, skipped version) is written by the UI thread through `record` / `skip`.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Callable, Protocol

from kelid.domain.update_check import (CHECK_INTERVAL_S, CHANNELS, ManifestError, UpdateResult, UpdateSettings, Verifier,
                                       evaluate)
from kelid.services.update_fetcher import MANIFEST_URLS, FetchError, NotPublished
from kelid.services.update_store import UpdateStore

log = logging.getLogger("kelid.update")


class Fetcher(Protocol):
    def fetch(self, url: str) -> bytes: ...


class UpdateService:
    def __init__(self, fetcher: Fetcher, verify: Verifier, store: UpdateStore, current_version: str, *,
                 configured: bool = True, clock: Callable[[], float] = time.time):
        self._fetcher, self._verify, self._store = fetcher, verify, store
        self.current_version, self.configured, self._clock = current_version, configured, clock

    def settings(self) -> UpdateSettings:
        return self._store.load()

    def is_due(self) -> bool:
        s = self._store.load()
        return self.configured and s.enabled and self._clock() - s.last_check >= CHECK_INTERVAL_S

    def check(self, manual: bool) -> UpdateResult:
        """manual=True is a user-initiated one-off and works even while the opt-in is off; automatic checks need the opt-in."""
        s, now = self._store.load(), self._clock()
        if not self.configured:
            return UpdateResult("failed", reason="This build has no update keys, so it cannot check for updates.", checked_at=now)
        if not manual and not s.enabled:
            return UpdateResult("disabled", checked_at=now)
        if s.channel not in CHANNELS:
            return UpdateResult("failed", reason="Unknown update channel.", checked_at=now)
        try:
            raw = self._fetcher.fetch(MANIFEST_URLS[s.channel])
            info, seq = evaluate(raw, verify=self._verify, channel=s.channel, current=self.current_version, settings=s,
                                 now=datetime.fromtimestamp(now, timezone.utc))
        except NotPublished:
            log.info("update check: nothing published for channel %s", s.channel)
            return UpdateResult("failed", reason=f"No update information has been published yet for the {s.channel} channel.", checked_at=now)
        except FetchError as exc:
            log.info("update check failed: %s", exc)
            return UpdateResult("failed", reason="Could not reach the update server.", checked_at=now)
        except ManifestError as exc:
            log.warning("update information refused (%s)", exc.code)
            return UpdateResult("failed", reason=str(exc), checked_at=now)
        if info is None:
            return UpdateResult("up_to_date", sequence=seq, checked_at=now)
        return UpdateResult("available", info=info, sequence=seq, checked_at=now)

    def record(self, result: UpdateResult) -> None:
        """Remember a finished check (UI thread). A failed attempt still counts as a check so a dead network is not retried every start."""
        if result.status == "disabled":
            return
        changes: dict = {"last_check": result.checked_at}
        if result.sequence is not None and result.sequence > self._store.load().highest_sequence:
            changes["highest_sequence"] = result.sequence
        self._store.update(**changes)

    def set_enabled(self, enabled: bool) -> None:
        self._store.update(enabled=enabled)

    def set_channel(self, channel: str) -> None:
        if channel in CHANNELS:
            self._store.update(channel=channel)

    def skip(self, version: str) -> None:
        self._store.update(skipped_version=version)
