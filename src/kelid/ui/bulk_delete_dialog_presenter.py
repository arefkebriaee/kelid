"""Logic of the bulk-delete dialog (FR-KEY-019, -020, SAFE-008). One dialog, four phases: scan the keys that match the
filter (dry run, nothing is written), preview (count, sample, the exact filter), delete in batches with progress and
Cancel, report. No PySide. Calls its own view through a Protocol."""
from __future__ import annotations

from typing import Callable, Protocol

from kelid.domain import write_results as wr
from kelid.domain.decoders import escape_name
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import MAX_BULK_BATCH, BulkDelete

SCAN_COUNT = 1000
MAX_MATCHES = 1_000_000        # the dry run holds at most this many keys in memory
SAMPLE = 20


class BulkDeleteView(Protocol):
    def set_content(self, title: str, filter_text: str) -> None: ...
    def set_headline(self, text: str) -> None: ...
    def set_detail(self, text: str) -> None: ...
    def set_progress(self, value: int | None, maximum: int) -> None: ...      # None: busy, no known total
    def set_typed_prompt(self, prompt: str) -> None: ...                       # "" hides the field
    def set_buttons(self, primary: str, primary_enabled: bool, primary_visible: bool, cancel: str,
                    cancel_enabled: bool) -> None: ...
    def close_dialog(self) -> None: ...


Watch = Callable[[object, Callable[[object], None]], None]


class BulkDeletePresenter:
    def __init__(self, view: BulkDeleteView, session, watch: Watch, profile: ConnectionProfile, pattern: str,
                 types: set[str] | frozenset[str], on_done: Callable[[int], None],
                 max_matches: int = MAX_MATCHES, batch: int = MAX_BULK_BATCH):
        self._view, self._session, self._watch, self._profile = view, session, watch, profile
        self._pattern = pattern.strip()
        self._types = frozenset(types)
        self._on_done, self._max, self._batch = on_done, max_matches, min(batch, MAX_BULK_BATCH)
        self._gen = 0
        self._phase = "scan"
        self._keys: list[bytes] = []
        self._kinds: list[str] = []
        self._scanned = 0
        self._capped = False
        self._expected: str | None = profile.name if profile.env == "prod" else None
        self._stop = False
        self._at = 0                       # keys handled by finished batches
        self._deleted = self._gone = self._changed = 0
        self._failed = self._unknown = 0
        self._reason = ""

    # ---- the filter, said the same way in every phase ----------------------------------------------
    def filter_text(self) -> str:
        pat = self._pattern or "*"
        kinds = ", ".join(sorted(self._types)) if self._types else "all types"
        return f"Pattern: {pat}   ·   Types: {kinds}   ·   Database {self._session.info.db if self._session.info else self._profile.db}"

    @property
    def phase(self) -> str:
        return self._phase

    # ---- events from the view ----------------------------------------------------------------------
    def on_opened(self) -> None:
        self._view.set_content("Delete keys by pattern", self.filter_text())
        self._view.set_typed_prompt("")
        self._view.set_headline("Looking for matching keys…")
        self._view.set_detail("Nothing is deleted yet. This only reads the key names.")
        self._view.set_progress(None, 0)
        self._view.set_buttons("Delete", False, False, "Cancel", True)
        self._scan(0)

    def on_typed(self, text: str) -> None:
        if self._phase == "preview":
            self._view.set_buttons(self._delete_label(), self._expected is None or text == self._expected, True, "Cancel", True)

    def on_primary(self, typed: str = "") -> None:
        if self._phase == "preview":
            if self._expected is not None and typed != self._expected:
                return
            self._start_delete()
        elif self._phase == "report":
            self._close()

    def on_cancel(self) -> None:
        if self._phase == "delete":
            self._stop = True
            self._view.set_buttons("Delete", False, False, "Stopping…", False)
        else:
            self._close()

    def _close(self) -> None:
        self._gen += 1
        self._phase = "closed"
        self._view.close_dialog()

    # ---- phase 1: dry run ---------------------------------------------------------------------------
    def _scan(self, cursor: int) -> None:
        gen = self._gen
        self._watch(self._session.scan_page(cursor, self._pattern or None, SCAN_COUNT), lambda r: self._scanned_page(r, gen))

    def _scanned_page(self, r: object, gen: int) -> None:
        if gen != self._gen or self._phase != "scan":
            return
        if isinstance(r, BaseException):
            self._phase = "report"
            self._view.set_progress(0, 1)
            self._view.set_headline("Could not read the keys")
            self._view.set_detail(f"{r}\n\nNothing was deleted.")
            self._view.set_buttons("Close", True, True, "Cancel", False)
            return
        self._scanned += len(r.keys)
        for k, t in zip(r.keys, r.types):
            if not self._types or t in self._types:
                if len(self._keys) < self._max:
                    self._keys.append(k)
                    self._kinds.append(t)
                else:
                    self._capped = True
        if r.cursor == 0 or self._capped:
            self._preview()
            return
        self._view.set_headline(f"Looking for matching keys… {len(self._keys):,} found, {self._scanned:,} scanned")
        self._scan(r.cursor)

    def _delete_label(self) -> str:
        return f"Delete {len(self._keys):,} keys"

    def _preview(self) -> None:
        self._phase = "preview"
        n = len(self._keys)
        self._view.set_progress(0, 1)
        if n == 0:
            self._phase = "report"
            self._view.set_headline("No keys match")
            self._view.set_detail(f"{self._scanned:,} keys were scanned. Nothing to delete.")
            self._view.set_buttons("Close", True, True, "Cancel", False)
            return
        order = sorted(range(n), key=self._keys.__getitem__)          # a readable sample, and a steady delete order
        self._keys, self._kinds = [self._keys[i] for i in order], [self._kinds[i] for i in order]
        more = f"\n… and {n - SAMPLE:,} more" if n > SAMPLE else ""
        sample = "\n".join(escape_name(k) + f"    ({t})" for k, t in list(zip(self._keys, self._kinds))[:SAMPLE])
        cap = (f"\n\nThe list stops at {self._max:,} keys; more keys match. Run it again after this to delete the rest."
               if self._capped else "")
        self._view.set_headline(f"{n:,} keys match. Nothing has been deleted yet.")
        self._view.set_detail(f"First {min(n, SAMPLE)} of {n:,}:\n{sample}{more}{cap}\n\nExpected effect: each key is removed with "
                              f"UNLINK in batches of {self._batch}, only if it is still the type listed above. This cannot be "
                              "undone. Keys added after this preview are not touched.")
        self._view.set_typed_prompt(f'Type "{self._expected}" to confirm' if self._expected is not None else "")
        self._view.set_buttons(self._delete_label(), self._expected is None, True, "Cancel", True)

    # ---- phase 2: delete ----------------------------------------------------------------------------
    def _start_delete(self) -> None:
        self._phase = "delete"
        self._view.set_typed_prompt("")
        self._view.set_buttons("Delete", False, False, "Stop", True)
        self._view.set_headline(f"Deleting… 0 of {len(self._keys):,}")
        self._view.set_progress(0, len(self._keys))
        self._next_batch()

    def _next_batch(self) -> None:
        n = len(self._keys)
        if self._stop or self._reason or self._at >= n:
            self._finish()
            return
        lo = self._at
        keys, kinds = tuple(self._keys[lo:lo + self._batch]), tuple(self._kinds[lo:lo + self._batch])
        gen = self._gen
        self._watch(self._session.write(BulkDelete(keys, kinds)), lambda r: self._batch_done(r, len(keys), gen))

    def _batch_done(self, r: object, size: int, gen: int) -> None:
        if gen != self._gen or self._phase != "delete":
            return
        if isinstance(r, wr.BulkDone):
            self._deleted += r.deleted
            self._gone += r.gone
            self._changed += r.changed
            self._at += size
            n = len(self._keys)
            self._view.set_progress(self._at, n)
            self._view.set_headline(f"Deleting… {self._at:,} of {n:,}")
        elif isinstance(r, wr.Rejected):
            self._failed += size
            self._reason = f"The server refused a batch ({r.code}): {r.message}"
        elif isinstance(r, wr.NotSent):
            self._reason = f"Stopped: {r.reason}"
        elif isinstance(r, wr.OutcomeUnknown):
            self._unknown += size
            self._reason = "Connection lost: the last batch may or may not have been applied and will not be sent again."
        else:
            self._unknown += size
            self._reason = f"Stopped: {r}"
        self._next_batch()

    # ---- phase 3: report ------------------------------------------------------------------------------
    def report_lines(self) -> list[str]:
        n = len(self._keys)
        done = self._at
        left = n - done - self._failed - self._unknown
        lines = [f"Preview: {n:,} keys matched.",
                 f"Deleted: {self._deleted:,}", f"Already gone: {self._gone:,}",
                 f"Skipped (the key is now another type): {self._changed:,}", f"Failed: {self._failed:,}"]
        if self._unknown:
            lines.append(f"Outcome unknown: {self._unknown:,}")
        lines.append(f"Not attempted: {left:,}")
        lines.append("")
        if self._deleted == n:
            lines.append(f"Deleted {self._deleted:,} of the {n:,} keys in the preview.")
        else:
            lines.append(f"Preview {n:,}, deleted {self._deleted:,}: a difference of {n - self._deleted:,}.")
        lines.append("Keys added after the preview were not touched.")
        return lines

    def _finish(self) -> None:
        self._phase = "report"
        stopped = self._stop and not self._reason and self._at < len(self._keys)
        head = ("Stopped" if stopped else "Stopped early" if self._reason else "Done")
        self._view.set_progress(self._at, max(1, len(self._keys)))
        self._view.set_headline(f"{head}: deleted {self._deleted:,} of {len(self._keys):,} keys")
        self._view.set_detail("\n".join([*([self._reason, ""] if self._reason else []), *self.report_lines()]))
        self._view.set_buttons("Close", True, True, "Cancel", False)
        if self._deleted:
            self._on_done(self._deleted)
