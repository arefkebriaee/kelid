"""Pub/Sub messages, the capped queue between reader and UI, and the capped log (V1-C, FR-PUB-004, -005). Pure, Qt-free.

Counting rule, always true: received = shown + dropped + waiting. Ageing out of the log and filtering are not drops."""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass

MAX_WAITING = 20_000                  # messages between the reader and the UI
MAX_LOG = 10_000                      # messages kept in the log (PRD FR-PUB-004)
MAX_BYTES = 64 * 1024 * 1024          # byte cap for each of the two
MAX_PAYLOAD = 64 * 1024               # bytes kept of one payload
BATCH = 2_000                         # messages moved to the log per drain

CHANNEL, PATTERN = "channel", "pattern"


@dataclass(slots=True)
class Message:
    ts: float
    channel: bytes
    payload: bytes                    # at most MAX_PAYLOAD bytes
    size: int                         # the true payload length
    pattern: bytes | None = None      # None: delivered by a channel subscription
    gap: str = ""                     # non-empty: not a message but a marker ("connection lost")
    seq: int = 0

    @property
    def cost(self) -> int:
        return len(self.payload) + len(self.channel) + len(self.pattern or b"")

    @property
    def truncated(self) -> bool:
        return self.size > len(self.payload)


def message(channel: bytes, payload: bytes, pattern: bytes | None = None, ts: float | None = None,
            limit: int = MAX_PAYLOAD) -> Message:
    kept = payload if len(payload) <= limit else payload[:limit]
    return Message(time.time() if ts is None else ts, channel, kept, len(payload), pattern)


def gap_marker(text: str, ts: float | None = None) -> Message:
    return Message(time.time() if ts is None else ts, b"", b"", 0, gap=text)


@dataclass(frozen=True)
class Counts:
    received: int = 0
    shown: int = 0
    dropped: int = 0
    waiting: int = 0


class Inbox:
    """Thread-safe queue with a count and a byte cap. The reader puts, the UI takes; overflow drops the oldest."""

    def __init__(self, max_items: int = MAX_WAITING, max_bytes: int = MAX_BYTES):
        self.max_items, self.max_bytes = max_items, max_bytes
        self._lock = threading.Lock()
        self._q: deque[Message] = deque()
        self._bytes = self._received = self._shown = self._dropped = self._gaps = 0

    def mark(self, text: str) -> None:
        """A gap marker in arrival order. It is not a message: it is never counted and never dropped."""
        with self._lock:
            self._q.append(gap_marker(text))
            self._gaps += 1

    def put(self, m: Message) -> None:
        with self._lock:
            self._received += 1
            self._q.append(m)
            self._bytes += m.cost
            while len(self._q) - self._gaps > self.max_items or (self._bytes > self.max_bytes and len(self._q) - self._gaps > 1):
                markers = []
                while self._q[0].gap:
                    markers.append(self._q.popleft())
                self._bytes -= self._q.popleft().cost
                self._q.extendleft(reversed(markers))
                self._dropped += 1

    def take(self, n: int = BATCH) -> list[Message]:
        with self._lock:
            out = [self._q.popleft() for _ in range(min(n, len(self._q)))]
            self._bytes -= sum(m.cost for m in out)
            gaps = sum(1 for m in out if m.gap)
            self._gaps -= gaps
            self._shown += len(out) - gaps
            return out

    def clear(self) -> None:
        with self._lock:
            self._q.clear()
            self._bytes = self._received = self._shown = self._dropped = self._gaps = 0

    def counts(self) -> Counts:
        with self._lock:
            return Counts(self._received, self._shown, self._dropped, len(self._q) - self._gaps)


@dataclass(frozen=True)
class Filters:
    channel: str = ""                 # part of the channel name
    pattern: bytes | None = None      # None: any; b"": channel subscriptions only; else that pattern
    text: str = ""                    # part of the payload

    @property
    def active(self) -> bool:
        return bool(self.channel or self.text) or self.pattern is not None

    def matches(self, m: Message) -> bool:
        if m.gap:
            return True               # a gap stays visible: hiding it would look like nothing was lost
        if self.pattern is not None and (m.pattern or b"") != self.pattern:
            return False
        if self.channel and _fold(self.channel) not in m.channel.lower():
            return False
        return not self.text or _fold(self.text) in m.payload.lower()


def _fold(needle: str) -> bytes:
    return needle.encode("utf-8", "surrogateescape").lower()      # ASCII case only, the same as bytes.lower()


class MessageLog:
    """The last messages, oldest first, and the filtered view of them. ``append`` says how the view changed."""

    def __init__(self, max_items: int = MAX_LOG, max_bytes: int = MAX_BYTES):
        self.max_items, self.max_bytes = max_items, max_bytes
        self._all: deque[Message] = deque()
        self._bytes = 0
        self._seq = 0
        self._gaps = 0
        self.filters = Filters()
        self.visible: list[Message] = []
        self.aged_out = 0

    def __len__(self) -> int:
        return len(self._all)

    @property
    def messages(self) -> int:
        """Messages in the log; gap markers are rows, not messages."""
        return len(self._all) - self._gaps

    def holds(self, m: Message) -> bool:
        return bool(self._all) and m.seq >= self._all[0].seq

    def append(self, batch: list[Message]) -> tuple[int, list[Message]]:
        """(rows removed from the front of the view, rows added at its end)."""
        for m in batch:
            self._seq += 1
            m.seq = self._seq
            self._all.append(m)
            self._bytes += m.cost
            self._gaps += bool(m.gap)
        while len(self._all) > self.max_items or (self._bytes > self.max_bytes and len(self._all) > 1):
            old = self._all.popleft()
            self._bytes -= old.cost
            self._gaps -= bool(old.gap)
            self.aged_out += 1
        first = self._all[0].seq if self._all else self._seq + 1
        removed = 0
        while removed < len(self.visible) and self.visible[removed].seq < first:
            removed += 1
        del self.visible[:removed]
        added = [m for m in batch if m.seq >= first and self.filters.matches(m)]
        self.visible += added
        return removed, added

    def set_filters(self, filters: Filters) -> list[Message]:
        self.filters = filters
        self.visible = [m for m in self._all if filters.matches(m)]
        return self.visible

    def clear(self) -> None:
        self._all.clear()
        self._bytes = self.aged_out = self._gaps = 0
        self.visible = []
