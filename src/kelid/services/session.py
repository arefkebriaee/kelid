"""One Session per open server: owns the client and a single worker thread. Qt-free.

All client access happens on the session's own thread, so a slow or dead server never blocks
the UI or another session (FR-CONN-019, FR-CONN-035). Methods return concurrent Futures.
"""
from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Callable

from kelid.domain.profile import ConnectionProfile
from kelid.services import command_gate
from kelid.services.client_factory import open_client

TYPE_CODES = ("string", "hash", "list", "set", "zset", "stream")


@dataclass
class SessionInfo:
    product: str
    version: str
    protocol: int
    db: int
    dbsize: int
    databases: dict[int, int] = field(default_factory=dict)  # db index -> key count (INFO keyspace)


@dataclass
class ScanPage:
    cursor: int
    keys: list[bytes]
    types: list[str]  # TYPE names, "other" when unknown or expired
    ttls: list[int]   # seconds, -1 = no TTL, -2 = gone


def _text(v) -> str:
    return v.decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) else str(v)


class Session:
    def __init__(self, profile: ConnectionProfile, password_provider: Callable[[], str | None],
                 opener=open_client):
        self.profile = profile
        self._password_provider = password_provider
        self._opener = opener
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"kelid-{profile.name[:20]}")
        self._client = None
        self._closed = False
        self._lock = threading.Lock()
        self.info: SessionInfo | None = None

    # ---- public API: every method returns a Future ----------------------------
    def connect(self) -> Future:
        return self._submit(self._connect)

    def scan_page(self, cursor: int, match: str | None, count: int = 1000) -> Future:
        return self._submit(self._scan_page, cursor, match, count)

    def dbsize(self) -> Future:
        return self._submit(lambda: int(self._exec("DBSIZE")))

    def keyspace(self) -> Future:
        return self._submit(self._keyspace)

    def switch_db(self, db: int) -> Future:
        return self._submit(self._switch_db, db)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._pool.submit(self._close_client)
        except RuntimeError:
            pass
        self._pool.shutdown(wait=False)

    # ---- worker-thread side ----------------------------------------------------
    def _submit(self, fn, *args) -> Future:
        try:
            return self._pool.submit(fn, *args)
        except RuntimeError:  # closed
            f: Future = Future()
            f.set_exception(RuntimeError("Session is closed"))
            return f

    def _exec(self, *args):
        command_gate.check(str(args[0]))
        return self._client.execute_command(*args)

    def _connect(self) -> SessionInfo:
        self._close_client()
        password = self._password_provider()
        client, proto, product, version = self._opener(self.profile, password)
        self._client = client
        self.info = SessionInfo(product, version, proto, self.profile.db, int(self._exec("DBSIZE")),
                                self._keyspace())
        return self.info

    def _keyspace(self) -> dict[int, int]:
        raw = self._exec("INFO", "keyspace")
        out: dict[int, int] = {}
        for name, val in (raw or {}).items():
            name = _text(name)
            if name.startswith("db") and name[2:].isdigit():
                out[int(name[2:])] = int(val["keys"]) if isinstance(val, dict) else 0
        return out

    def _switch_db(self, db: int) -> SessionInfo:
        assert self.info is not None
        self.profile = replace(self.profile, db=db)
        self._connect()
        return self.info

    def _scan_page(self, cursor: int, match: str | None, count: int) -> ScanPage:
        args: list = ["SCAN", cursor]
        if match and match != "*":
            args += ["MATCH", match]
        args += ["COUNT", count]
        res = self._exec(*args)
        next_cursor, keys = int(res[0]), list(res[1])
        types: list[str] = []
        ttls: list[int] = []
        if keys:
            pipe = self._client.pipeline(transaction=False)
            for k in keys:
                command_gate.check("TYPE"); pipe.execute_command("TYPE", k)
                command_gate.check("PTTL"); pipe.execute_command("PTTL", k)
            out = pipe.execute(raise_on_error=False)
            for i in range(len(keys)):
                t, ms = out[2 * i], out[2 * i + 1]
                t = _text(t) if not isinstance(t, Exception) else "other"
                types.append(t if t in TYPE_CODES else "other")
                ms = ms if isinstance(ms, int) else -1
                ttls.append(ms if ms < 0 else max(1, (ms + 999) // 1000))
        return ScanPage(next_cursor, keys, types, ttls)

    def _close_client(self) -> None:
        c, self._client = self._client, None
        if c is not None:
            try:
                c.close()
            except Exception:
                pass
