"""Console command history, one file per server (FR-CLI-003). Lines are stored masked: a password never reaches the disk."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

LIMIT = 1000


class HistoryStore:
    def __init__(self, path: Path | None, limit: int | Callable[[], int] = LIMIT):
        self.path, self._limit = (Path(path) if path else None), limit
        self._items: list[str] = []
        if self.path and self.path.exists():
            for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    self._items.append(str(json.loads(line)["c"]))
                except (ValueError, KeyError, TypeError):
                    continue          # a damaged line is skipped, never fatal
            self._items = self._items[-self.limit:]

    @property
    def limit(self) -> int:
        """Read each time, so a changed setting applies to an open console."""
        return self._limit() if callable(self._limit) else self._limit

    def items(self) -> list[str]:
        return list(self._items)

    def add(self, line: str) -> None:
        """Remember one masked command line; the same line twice in a row is kept once."""
        if not line.strip() or (self._items and self._items[-1] == line):
            return
        self._items.append(line)
        over = len(self._items) > self.limit
        if over:
            self._items = self._items[-self.limit:]
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if over:
            text = "".join(json.dumps({"c": x}, ensure_ascii=True) + "\n" for x in self._items)
            tmp = self.path.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as fh:
                fh.write(text)
            os.replace(tmp, self.path)
        else:
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, (json.dumps({"c": line}, ensure_ascii=True) + "\n").encode("ascii"))
            finally:
                os.close(fd)

    def search(self, query: str) -> list[str]:
        """Newest first, lines that contain ``query`` (case-insensitive)."""
        q = query.lower()
        seen, out = set(), []
        for x in reversed(self._items):
            if q in x.lower() and x not in seen:
                seen.add(x)
                out.append(x)
        return out
