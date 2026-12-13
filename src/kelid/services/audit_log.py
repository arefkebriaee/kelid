"""Append-only audit of writes (SAFE-015, ADR-0023). One line per write; never value contents or secrets."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Protocol

from kelid.domain.command_log import escape_arg
from kelid.domain.write_commands import WriteCommand, digest

MAX_BYTES = 5 * 1024 * 1024


class AuditSink(Protocol):
    def record(self, line: dict) -> None: ...


class NullAudit:
    def record(self, line: dict) -> None:
        pass


class MemoryAudit:
    def __init__(self):
        self.lines: list[dict] = []

    def record(self, line: dict) -> None:
        self.lines.append(line)


class FileAuditSink:
    def __init__(self, path: Path, max_bytes: int = MAX_BYTES):
        self.path, self.max_bytes = Path(path), max_bytes
        self._lock = threading.Lock()

    def record(self, line: dict) -> None:
        text = json.dumps(line, ensure_ascii=True, sort_keys=True) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size + len(text) > self.max_bytes:
                os.replace(self.path, self.path.with_suffix(self.path.suffix + ".1"))
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, text.encode("ascii"))
            finally:
                os.close(fd)


def audit_line(server: str, env: str, db: int, cmd: WriteCommand, op_id: int, result: str) -> dict:
    """What is recorded: names, key, lengths and a digest of the new value. Never the value."""
    return {
        "ts": round(time.time(), 3), "server": server, "env": env, "db": db, "op": op_id,
        "command": type(cmd).__name__, "mode": getattr(cmd, "mode", ""),
        "key": escape_arg(cmd.key)[:200], "key_len": len(cmd.key),
        "field": escape_arg(cmd.field)[:200] if hasattr(cmd, "field") else "",
        "value_len": len(getattr(cmd, "value", b"")), "value_sha256": digest(getattr(cmd, "value", b"")),
        "result": result,
    }
