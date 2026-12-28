"""Redis stream types and reply parsers (V1-B, read part). Pure: no I/O, no Qt.

Replies are parsed from the raw server shape (RESP2 flat lists or RESP3 maps), so duplicate field
names of an entry survive. A value the server does not send is ``None``, never zero.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass

UINT64 = (1 << 64) - 1


@dataclass(frozen=True, order=True)
class StreamId:
    ms: int
    seq: int

    @classmethod
    def parse(cls, raw: bytes | str) -> "StreamId":
        text = raw.decode("ascii") if isinstance(raw, (bytes, bytearray)) else raw
        ms, _, seq = text.partition("-")
        return cls(int(ms), int(seq or 0))

    def next(self) -> "StreamId | None":
        if self.seq < UINT64:
            return StreamId(self.ms, self.seq + 1)
        return StreamId(self.ms + 1, 0) if self.ms < UINT64 else None

    def prev(self) -> "StreamId | None":
        if self.seq > 0:
            return StreamId(self.ms, self.seq - 1)
        return StreamId(self.ms - 1, UINT64) if self.ms > 0 else None

    def __str__(self) -> str:
        return f"{self.ms}-{self.seq}"

    def utc_text(self) -> str:
        """The ID's millisecond part as UTC date and time; the raw ID when it is not a plausible time."""
        try:
            t = _dt.datetime.fromtimestamp(self.ms / 1000, _dt.timezone.utc)
        except (OverflowError, OSError, ValueError):
            return str(self)
        return f"{t:%Y-%m-%d %H:%M:%S}.{self.ms % 1000:03d}" + (f" #{self.seq}" if self.seq else "")


def parse_bound(text: str) -> str:
    """A From / To box -> an XRANGE bound. Accepts a raw ID, milliseconds or a UTC date (and time).

    A bound without a sequence part is left without one: the server then reads it as "first" or "last"
    sequence, depending on which end it is.
    """
    t = text.strip()
    if not t:
        return ""
    ms, dash, seq = t.partition("-")
    if ms.isdigit() and (not dash or seq.isdigit()):
        if int(ms) > UINT64 or (dash and int(seq) > UINT64):
            raise ValueError("The ID is too large")
        return t
    try:
        d = _dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Use a UTC date like 2026-12-28 14:30, or an ID like 1700000000000-0") from None
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.timezone.utc)
    value = int(d.timestamp() * 1000)
    if value < 0:
        raise ValueError("The date is before 1970")
    return str(value)


@dataclass(frozen=True)
class Entry:
    id: StreamId
    fields: tuple[tuple[bytes, bytes], ...]

    @property
    def size(self) -> int:
        return sum(len(k) + len(v) for k, v in self.fields)


@dataclass(frozen=True)
class EntryPage:
    entries: tuple[Entry, ...]          # newest first
    has_older: bool = False
    has_newer: bool = False
    missing: bool = False               # the key no longer exists


@dataclass(frozen=True)
class Summary:
    length: int | None
    first_id: StreamId | None = None
    last_id: StreamId | None = None
    last_generated_id: StreamId | None = None
    groups: int | None = None
    entries_added: int | None = None
    max_deleted_id: StreamId | None = None
    note: str = ""                      # why the details are missing (for example an ACL denial)


@dataclass(frozen=True)
class Group:
    name: bytes
    consumers: int | None
    pending: int | None
    last_delivered: StreamId | None
    lag: int | None


@dataclass(frozen=True)
class Consumer:
    name: bytes
    pending: int | None
    idle_ms: int | None
    inactive_ms: int | None


@dataclass(frozen=True)
class PendingSummary:
    count: int
    first_id: StreamId | None
    last_id: StreamId | None
    consumers: tuple[tuple[bytes, int], ...] = ()


@dataclass(frozen=True)
class PendingRow:
    id: StreamId
    consumer: bytes
    idle_ms: int
    deliveries: int


@dataclass(frozen=True)
class PendingPage:
    rows: tuple[PendingRow, ...]
    next_start: StreamId | None         # None: this is the last page


# ---- reply parsers ---------------------------------------------------------------
def pairs(reply) -> list[tuple]:
    """A map in either protocol (RESP3 dict or RESP2 flat list) as ordered pairs."""
    if reply is None:
        return []
    if isinstance(reply, dict):
        return list(reply.items())
    return [(reply[i], reply[i + 1]) for i in range(0, len(reply) - 1, 2)]


def _map(reply) -> dict[str, object]:
    return {(k.decode("utf-8", "replace") if isinstance(k, (bytes, bytearray)) else str(k)): v for k, v in pairs(reply)}


def _int(v) -> int | None:
    return None if v is None else int(v)


def _id(v) -> StreamId | None:
    return None if v is None else StreamId.parse(v)


def parse_entries(reply) -> list[Entry]:
    """XRANGE / XREVRANGE. A deleted entry can come back with nil fields."""
    out = []
    for item in reply or []:
        if item is None:
            continue
        sid, fields = item[0], item[1]
        out.append(Entry(StreamId.parse(sid), tuple((bytes(k), bytes(v)) for k, v in pairs(fields))))
    return out


def parse_summary(length: int | None, reply) -> Summary:
    m = _map(reply)

    def entry_id(name: str) -> StreamId | None:
        e = m.get(name)
        return StreamId.parse(e[0]) if e else None

    return Summary(length if length is not None else _int(m.get("length")), entry_id("first-entry"),
                   entry_id("last-entry"), _id(m.get("last-generated-id")), _int(m.get("groups")),
                   _int(m.get("entries-added")), _id(m.get("max-deleted-entry-id")))


def parse_groups(reply) -> list[Group]:
    out = []
    for item in reply or []:
        m = _map(item)
        out.append(Group(bytes(m["name"]), _int(m.get("consumers")), _int(m.get("pending")),
                         _id(m.get("last-delivered-id")), _int(m.get("lag"))))
    return out


def parse_consumers(reply) -> list[Consumer]:
    out = []
    for item in reply or []:
        m = _map(item)
        out.append(Consumer(bytes(m["name"]), _int(m.get("pending")), _int(m.get("idle")), _int(m.get("inactive"))))
    return out


def parse_pending_summary(reply) -> PendingSummary:
    count, first, last, consumers = reply[0], reply[1], reply[2], reply[3]
    return PendingSummary(int(count), _id(first), _id(last),
                          tuple((bytes(n), int(c)) for n, c in (consumers or [])))


def parse_pending(reply) -> list[PendingRow]:
    return [PendingRow(StreamId.parse(r[0]), bytes(r[1]), int(r[2]), int(r[3])) for r in reply or []]
