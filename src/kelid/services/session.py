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
from kelid.services.command_log import CommandLog
from kelid.domain.paging import PAGE_ROWS, Deduper, Page, format_score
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


MAX_STRING_BYTES = 1 << 20   # stream values only (the string viewer chunks: see CHUNK)
MAX_ITEMS = PAGE_ROWS        # stream values only
CHUNK = 4 << 20              # one GETRANGE of a string
MAX_STRING_VIEW = 16 << 20   # a string is never loaded beyond this (FR-VAL-012)
MAX_SCAN_TRIPS = 20          # round trips per page request: a SCAN page may come back short or empty
SIZE_COMMANDS = {"string": "STRLEN", "hash": "HLEN", "list": "LLEN", "set": "SCARD", "zset": "ZCARD",
                 "stream": "XLEN"}


@dataclass
class ValueHead:
    """What the server says about a key right now (the scan listing may be stale)."""
    key: bytes
    type: str                     # a TYPE_CODES name, "other" for unknown types, "none" when missing
    ttl: int                      # seconds, -1 none, -2 gone
    size: int                     # bytes for a string, items otherwise
    raw_type: str = ""


@dataclass
class ValueData:
    key: bytes
    type: str
    ttl: int                      # seconds, -1 none, -2 gone
    size: int                     # bytes for a string, item count otherwise
    columns: list[str]
    rows: list[list[bytes]]       # a string has one row with one cell
    truncated: bool = False
    missing: bool = False


def _pairs(flat: list) -> list[list]:
    """RESP2 flat [a, b, a, b] or RESP3 nested [[a, b], ...] -> [[a, b], ...]."""
    if flat and isinstance(flat[0], (list, tuple)):
        return [list(x) for x in flat]
    return [[flat[i], flat[i + 1]] for i in range(0, len(flat) - 1, 2)]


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
        self.log = CommandLog()
        self._connections = 0

    # ---- public API: every method returns a Future ----------------------------
    def connect(self) -> Future:
        return self._submit(self._connect)

    def scan_page(self, cursor: int, match: str | None, count: int = 1000) -> Future:
        return self._submit(self._scan_page, cursor, match, count)

    def dbsize(self) -> Future:
        return self._submit(lambda: int(self._exec("DBSIZE")))

    def keyspace(self) -> Future:
        return self._submit(self._keyspace)

    def read_value(self, key: bytes, typ: str, ttl: int) -> Future:
        return self._submit(self._read_value, key, typ, ttl)

    def open_value(self, key: bytes) -> Future:
        return self._submit(self._open_value, key)

    def get_range(self, key: bytes, start: int, length: int) -> Future:
        return self._submit(lambda: bytes(self._exec("GETRANGE", key, start, start + length - 1) or b""))

    def read_page(self, key: bytes, typ: str, cursor: int, count: int = PAGE_ROWS,
                  seen: Deduper | None = None) -> Future:
        return self._submit(self._read_page, key, typ, cursor, count, seen)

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
        self.log.close()

    # ---- worker-thread side ----------------------------------------------------
    def _submit(self, fn, *args) -> Future:
        try:
            return self._pool.submit(fn, *args)
        except RuntimeError:  # closed
            f: Future = Future()
            f.set_exception(RuntimeError("Session is closed"))
            return f

    def _gate(self, *args) -> None:
        """Gate check; a refusal is logged as blocked (never sent) and re-raised."""
        name = args[0].decode("utf-8", "replace") if isinstance(args[0], (bytes, bytearray)) else str(args[0])
        try:
            command_gate.check(name)
        except command_gate.CommandNotAllowed as exc:
            self.log.blocked(args, str(exc))
            raise

    def _exec(self, *args):
        self._gate(*args)
        return self._client.execute_command(*args)

    def _connect(self) -> SessionInfo:
        self._close_client()
        password = self._password_provider()
        self.log.add_secret(password)
        self._connections += 1
        self.log.marker(f"-- connection #{self._connections}  {self.profile.host}:{self.profile.port}  DB {self.profile.db}")
        client, proto, product, version = self._opener(self.profile, password, self.log)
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
                self._gate("TYPE", k); pipe.execute_command("TYPE", k)
                self._gate("PTTL", k); pipe.execute_command("PTTL", k)
            out = pipe.execute(raise_on_error=False)
            for i in range(len(keys)):
                t, ms = out[2 * i], out[2 * i + 1]
                t = _text(t) if not isinstance(t, Exception) else "other"
                types.append(t if t in TYPE_CODES else "other")
                ms = ms if isinstance(ms, int) else -1
                ttls.append(ms if ms < 0 else max(1, (ms + 999) // 1000))
        return ScanPage(next_cursor, keys, types, ttls)

    def _open_value(self, key: bytes) -> ValueHead:
        pipe = self._client.pipeline(transaction=False)
        for cmd in ("TYPE", "PTTL"):
            self._gate(cmd, key); pipe.execute_command(cmd, key)
        t, ms = pipe.execute(raise_on_error=False)
        for r in (t, ms):
            if isinstance(r, BaseException):
                raise r
        raw = _text(t)
        if raw == "none":
            return ValueHead(key, "none", -2, 0, raw)
        typ = raw if raw in TYPE_CODES else "other"
        size = int(self._exec(SIZE_COMMANDS[typ], key)) if typ in SIZE_COMMANDS else 0
        ttl = ms if ms < 0 else max(1, (ms + 999) // 1000)
        return ValueHead(key, typ, ttl, size, raw)

    def _read_page(self, key: bytes, typ: str, cursor: int, count: int, seen: Deduper | None) -> Page:
        x = self._exec
        seen = seen if seen is not None else Deduper()
        if typ in ("hash", "set"):
            total = int(x("HLEN" if typ == "hash" else "SCARD", key))
            rows: list[list[bytes]] = []
            for _ in range(MAX_SCAN_TRIPS):
                res = x("HSCAN" if typ == "hash" else "SSCAN", key, cursor, "COUNT", count)
                cursor = int(res[0])
                body = res[1]
                if typ == "hash":
                    got = [list(p) for p in (list(body.items()) if isinstance(body, dict) else _pairs(list(body)))]
                else:
                    got = [[m] for m in body]
                rows += seen.filter(got)
                if cursor == 0 or len(rows) >= count:
                    break
            return Page(rows, cursor or None, total)
        if typ == "list":
            total = int(x("LLEN", key))
            items = x("LRANGE", key, cursor, cursor + count - 1)
            rows = [[str(cursor + i).encode(), v] for i, v in enumerate(items)]
        elif typ == "zset":
            total = int(x("ZCARD", key))
            pairs = _pairs(list(x("ZRANGE", key, cursor, cursor + count - 1, "WITHSCORES")))
            rows = [[m, format_score(sc)] for m, sc in pairs]
        else:
            raise ValueError(f"{typ} values are not paged")
        nxt = cursor + len(rows)
        return Page(rows, nxt if rows and nxt < total else None, total)

    def _read_value(self, key: bytes, typ: str, ttl: int) -> ValueData:
        x = self._exec
        n = MAX_ITEMS
        if typ == "string":
            size = int(x("STRLEN", key))
            if size == 0 and not int(x("EXISTS", key)):
                return ValueData(key, typ, ttl, 0, [], [], missing=True)
            data = x("GETRANGE", key, 0, MAX_STRING_BYTES - 1)
            return ValueData(key, typ, ttl, size, ["value"], [[bytes(data)]], size > MAX_STRING_BYTES)
        if typ == "hash":
            size = int(x("HLEN", key))
            rows: list[list[bytes]] = []
            cursor: int | bytes = 0
            while len(rows) < n:
                res = x("HSCAN", key, cursor, "COUNT", n)
                cursor = int(res[0])
                body = res[1]
                rows += [list(p) for p in (list(body.items()) if isinstance(body, dict) else _pairs(list(body)))]
                if cursor == 0:
                    break
            cols = ["field", "value"]
        elif typ == "list":
            size = int(x("LLEN", key))
            rows = [[str(i).encode(), v] for i, v in enumerate(x("LRANGE", key, 0, n - 1))]
            cols = ["index", "value"]
        elif typ == "set":
            size = int(x("SCARD", key))
            rows = []
            cursor = 0
            while len(rows) < n:
                res = x("SSCAN", key, cursor, "COUNT", n)
                cursor = int(res[0])
                rows += [[m] for m in res[1]]
                if cursor == 0:
                    break
            cols = ["member"]
        elif typ == "zset":
            size = int(x("ZCARD", key))
            rows = [[m, format_score(sc)] for m, sc in _pairs(list(x("ZRANGE", key, 0, n - 1, "WITHSCORES")))]
            cols = ["member", "score"]
        elif typ == "stream":
            size = int(x("XLEN", key))
            rows = []
            for sid, fields in x("XRANGE", key, "-", "+", "COUNT", n):
                kv = list(fields.items()) if isinstance(fields, dict) else _pairs(list(fields))
                rows.append([sid, b"  ".join(_text(k).encode() + b"=" + _text(v).encode() for k, v in kv)])
            cols = ["id", "fields"]
        else:
            return ValueData(key, typ, ttl, 0, [], [], missing=typ == "none")
        return ValueData(key, typ, ttl, size, cols, rows[:n], size > n or len(rows) > n,
                         missing=size == 0 and not rows)

    def _close_client(self) -> None:
        c, self._client = self._client, None
        if c is not None:
            try:
                c.close()
            except Exception:
                pass
