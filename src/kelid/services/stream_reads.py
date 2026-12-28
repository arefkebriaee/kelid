"""Bounded, read-only stream reads (V1-B). ``x`` is the session's gated execute function (worker thread).

No XREADGROUP, XACK or XCLAIM exists here: looking at a stream never changes group state (FR-STM-015).
"""
from __future__ import annotations

from kelid.domain import streams as st

PAGE_ENTRIES = 100
PAGE_BYTES = 4 << 20          # soft cap: Redis limits only by COUNT, so one huge entry can exceed it
FIRST_CHUNK = 10              # read a few entries first to learn their size
PAGE_PENDING = 500
MAX_GROUP_ROWS = 1000         # XINFO GROUPS / CONSUMERS cannot be paged; more rows are not shown


def _denied(exc: BaseException) -> bool:
    return "NOPERM" in str(exc) or type(exc).__name__ == "NoPermissionError"


def _collect(x, key: bytes, command: str, start: str, end: str, limit: int, cap: int) -> tuple[list[st.Entry], bool]:
    """Up to ``limit`` entries from ``start`` towards ``end`` in small chunks; True when more may follow."""
    got: list[st.Entry] = []
    size = 0
    count = min(FIRST_CHUNK, limit + 1)
    cursor = start
    while True:
        chunk = st.parse_entries(x(command, key, cursor, end, "COUNT", count))
        for e in chunk:
            got.append(e)
            size += e.size
        if len(chunk) < count:
            return got[:limit], len(got) > limit
        if len(got) > limit:
            return got[:limit], True
        if size >= cap:
            return got, True
        following = chunk[-1].id.prev() if command == "XREVRANGE" else chunk[-1].id.next()
        if following is None:
            return got[:limit], False
        cursor = str(following)
        average = max(1, size // len(got))
        count = max(1, min(PAGE_ENTRIES, limit + 1 - len(got), (cap - size) // average))


def entries(x, key: bytes, lo: str = "", hi: str = "", older_than: st.StreamId | None = None,
            newer_than: st.StreamId | None = None, limit: int = PAGE_ENTRIES, cap: int = PAGE_BYTES) -> st.EntryPage:
    """A page of entries, newest first. ``lo`` / ``hi`` bound the whole view ('' = open end)."""
    low, high = lo or "-", hi or "+"
    if newer_than is not None:
        start = newer_than.next()
        if start is not None:
            got, more = _collect(x, key, "XRANGE", str(start), high, limit, cap)
            if more:
                return st.EntryPage(tuple(reversed(got)), has_older=True, has_newer=True)
        # less than a full page is left above: show the newest page instead
    end = high
    if older_than is not None and newer_than is None:
        before = older_than.prev()
        if before is None:
            return st.EntryPage((), has_older=False, has_newer=True)
        end = str(before)
    got, more = _collect(x, key, "XREVRANGE", end, low, limit, cap)
    if not got:
        missing = str(_text(x("TYPE", key))) == "none"
        return st.EntryPage((), has_newer=older_than is not None and newer_than is None, missing=missing)
    return st.EntryPage(tuple(got), has_older=more, has_newer=older_than is not None and newer_than is None)


def _text(v) -> str:
    return v.decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) else str(v)


def entry(x, key: bytes, sid: st.StreamId) -> st.Entry | None:
    got = st.parse_entries(x("XRANGE", key, str(sid), str(sid), "COUNT", 1))
    return got[0] if got else None


def summary(x, key: bytes) -> st.Summary:
    """Length and XINFO STREAM; either can be denied on its own."""
    note = ""
    length = None
    try:
        length = int(x("XLEN", key))
    except Exception as exc:
        if not _denied(exc):
            raise
        note = str(exc)
    try:
        reply = x("XINFO", "STREAM", key)
    except Exception as exc:
        if not _denied(exc):
            raise
        return st.Summary(length, note=str(exc))
    result = st.parse_summary(length, reply)
    return st.Summary(**{**result.__dict__, "note": note}) if note else result


def groups(x, key: bytes) -> list[st.Group]:
    return st.parse_groups(x("XINFO", "GROUPS", key))


def consumers(x, key: bytes, group: bytes) -> list[st.Consumer]:
    return st.parse_consumers(x("XINFO", "CONSUMERS", key, group))


def pending_summary(x, key: bytes, group: bytes) -> st.PendingSummary:
    return st.parse_pending_summary(x("XPENDING", key, group))


def pending(x, key: bytes, group: bytes, start: st.StreamId | None = None, consumer: bytes | None = None,
            idle_ms: int = 0, limit: int = PAGE_PENDING) -> st.PendingPage:
    """One page of the pending list, oldest first. The idle filter makes the server scan the whole list."""
    args: list = ["XPENDING", key, group]
    if idle_ms > 0:
        args += ["IDLE", int(idle_ms)]
    args += [str(start) if start else "-", "+", limit + 1]
    if consumer is not None:
        args.append(consumer)
    rows = st.parse_pending(x(*args))
    following = rows[limit].id if len(rows) > limit else None
    return st.PendingPage(tuple(rows[:limit]), following)
