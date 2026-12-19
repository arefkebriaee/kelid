"""Probation marker for a freshly installed version, and rollback to the kept copy (FR-UPD-002, ADR-0027).

`begin` runs when an update is installed. Each start of the new version counts an attempt; reaching a healthy state (the
window stayed up for a while, or the user quit cleanly) clears the marker. Three starts without that restore the previous
file. A version that cannot start at all cannot restore itself: the previous file is then kept next to it as `<name>.prev`.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

MAX_ATTEMPTS = 3


class UpdateHealth:
    def __init__(self, path: Path):
        self.path = path

    def _read(self) -> dict | None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        ok = isinstance(d, dict) and all(isinstance(d.get(k), str) for k in ("from", "to", "path")) and isinstance(d.get("attempts"), int)
        return d if ok else None

    def _write(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(d, fh)
        os.replace(tmp, self.path)

    def begin(self, from_version: str, to_version: str, target: Path) -> None:
        self._write({"from": from_version, "to": to_version, "path": str(target), "attempts": 0})

    def on_start(self, running: str) -> str:
        """Returns "none", "probation" or "rollback"."""
        d = self._read()
        if d is None:
            self.path.unlink(missing_ok=True)
            return "none"
        if d["to"] != running:                      # another version is running (the user went back, or updated again)
            self.path.unlink(missing_ok=True)
            return "none"
        d["attempts"] += 1
        self._write(d)
        return "rollback" if d["attempts"] >= MAX_ATTEMPTS else "probation"

    def mark_healthy(self, running: str) -> None:
        """Clear the probation of `running`. The version that is being replaced quits cleanly too; that must not clear the
        probation of the version it just installed."""
        d = self._read()
        if d is None or d["to"] == running:
            self.path.unlink(missing_ok=True)

    def rollback(self) -> tuple[Path, str] | None:
        """Put the kept previous file back in place. Returns (path, previous version) or None when there is nothing to restore."""
        d = self._read()
        self.path.unlink(missing_ok=True)
        if d is None:
            return None
        target = Path(d["path"])
        prev = target.with_name(target.name + ".prev")
        if not prev.is_file():
            return None
        os.replace(prev, target)
        return target, d["from"]
