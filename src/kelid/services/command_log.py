"""Per-session command log: a bounded ring buffer fed from the transport (FR-LOG-001, T2.3).

The session's worker thread writes; the UI thread reads snapshots. Qt-free.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import replace
from typing import Callable, Protocol

from kelid.domain.command_log import LogEntry, redact

CAPACITY = 10_000


class CommandObserver(Protocol):
    def begin(self, args: tuple) -> int: ...
    def end(self, token: int, ok: bool, error: str = "") -> None: ...
    def blocked(self, args: tuple, reason: str) -> None: ...


class CommandLog:
    def __init__(self, capacity: int = CAPACITY):
        self._lock = threading.Lock()
        self._rows: deque[LogEntry] = deque(maxlen=capacity)
        self._pending: dict[int, tuple[LogEntry, float]] = {}
        self._seq = 0
        self._overflow = 0
        self._secrets: set[bytes] = set()
        self._subs: list[Callable[[], None]] = []
        self._dirty = False
        self._closed = False
        self.capacity = capacity
        self.write_count = 0           # commands that reached the transport (not blocked, not markers)
        self.blocked_count = 0
        self._op: int | None = None    # operation id stamped on entries while a write runs
        self.guard = None              # CommandGate checked at the transport (ADR-0017); set by the Session

    # ---- writer side (worker thread) ---------------------------------------------
    def add_secret(self, secret: str | None) -> None:
        if secret:
            with self._lock:
                self._secrets.add(secret.encode("utf-8", "surrogateescape"))

    @contextmanager
    def write_op(self, op_id: int):
        """Entries begun inside this block belong to the write operation ``op_id`` (worker thread only)."""
        self._op = op_id
        try:
            yield
        finally:
            self._op = None

    def _add(self, command: str, args: tuple[str, ...], status: str, error: str = "") -> LogEntry | None:
        with self._lock:
            if self._closed:
                return None
            self._seq += 1
            e = LogEntry(self._seq, time.time(), command, args, status, None, error,
                         self._op, "write" if self._op is not None else "read")
            if len(self._rows) == self._rows.maxlen:
                self._overflow += 1
            self._rows.append(e)
            self._notify_locked()
            return e

    def begin(self, args: tuple) -> int:
        with self._lock:
            secrets = frozenset(self._secrets)
        cmd, shown = redact(args, secrets)
        e = self._add(cmd, shown, "pending")
        if e is None:
            return 0
        with self._lock:
            self._pending[e.seq] = (e, time.perf_counter())
            self.write_count += 1
        return e.seq

    def sent(self, token: int) -> None:
        """The transport wrote the whole command to the socket (a later loss means the outcome is unknown)."""
        with self._lock:
            item = self._pending.get(token)
            if item is not None:
                item[0].sent = True

    def op_sent(self, op_id: int) -> bool:
        with self._lock:
            return any(e.sent for e in self._rows if e.op_id == op_id)

    def end(self, token: int, ok: bool, error: str = "") -> None:
        with self._lock:
            item = self._pending.pop(token, None)
            if item is None:
                return
            e, t0 = item
            e.duration_ms = (time.perf_counter() - t0) * 1000
            e.status = "ok" if ok else "error"
            if not ok and e.origin == "write" and error == "disconnected":
                e.status = "unknown"        # sent, reply lost: the outcome is not known (ADR-0021)
            e.error = error
            self._notify_locked()

    def blocked(self, args: tuple, reason: str) -> None:
        with self._lock:
            secrets = frozenset(self._secrets)
        cmd, shown = redact(args, secrets)
        if self._add(cmd, shown, "blocked", reason) is not None:
            with self._lock:
                self.blocked_count += 1

    def marker(self, text: str) -> None:
        self._add(text, (), "info")

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for e, _ in self._pending.values():
                e.status, e.error = ("unknown" if e.origin == "write" else "error"), "connection closed"
            self._pending.clear()
            self._notify_locked()

    # ---- reader side (UI thread) ---------------------------------------------------
    def snapshot(self, since_seq: int = 0) -> list[LogEntry]:
        with self._lock:
            return [replace(e) for e in self._rows if e.seq > since_seq]

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    @property
    def dropped(self) -> int:
        with self._lock:
            return self._overflow

    def clear(self) -> None:
        with self._lock:
            self._rows.clear()
            self._notify_locked()

    def subscribe(self, cb: Callable[[], None]) -> None:
        self._subs.append(cb)

    def _notify_locked(self) -> None:
        """Coalesced 'changed' ping; callbacks carry no data and run on the writer's thread."""
        if self._dirty:
            return
        self._dirty = True
        for cb in list(self._subs):
            try:
                cb()
            except Exception:
                pass

    def acknowledge(self) -> None:
        """The reader calls this before it pulls a snapshot, so the next change pings again."""
        with self._lock:
            self._dirty = False
