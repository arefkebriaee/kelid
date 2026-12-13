"""Operations whose outcome is unknown (ADR-0021). Worker thread writes, any thread may read."""
from __future__ import annotations

import threading

from kelid.domain.write_commands import WriteCommand


class WriteLedger:
    def __init__(self):
        self._lock = threading.Lock()
        self._next = 0
        self._unknown: dict[int, WriteCommand] = {}

    def new_op(self) -> int:
        with self._lock:
            self._next += 1
            return self._next

    def mark_unknown(self, op_id: int, cmd: WriteCommand) -> None:
        with self._lock:
            self._unknown[op_id] = cmd

    def get(self, op_id: int) -> WriteCommand | None:
        with self._lock:
            return self._unknown.get(op_id)

    def resolve(self, op_id: int) -> None:
        with self._lock:
            self._unknown.pop(op_id, None)

    def pending(self) -> list[int]:
        with self._lock:
            return sorted(self._unknown)
