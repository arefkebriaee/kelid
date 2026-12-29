"""One Session per open server: owns the client and a single worker thread. Qt-free.

All client access happens on the session's own thread, so a slow or dead server never blocks
the UI or another session (FR-CONN-019, FR-CONN-035). Methods return concurrent Futures.
"""
from __future__ import annotations

import random
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Callable

from kelid.domain.profile import ConnectionProfile
from kelid.services import command_gate
from kelid.domain import write_results as wr
from kelid.domain.write_commands import (CreateHash, CreateList, CreateSet, CreateZset, HashDelField, HashSetField, ListInsert,
                                         BulkDelete, KeyCopy, KeyDelete, KeyRename, KeyTtl, ListPush, ListRemove, ListSet, SaveString, SetAdd, SetRemove, SetString, WriteCommand, ZsetAdd, ZsetRemove, ZsetSetScore,
                                         Publish, StreamAck, StreamAdd, StreamDelete, plan as write_plan)
from kelid.services.audit_log import AuditSink, NullAudit, audit_line
from kelid.services.command_log import CommandLog
from kelid.domain import scripts
from kelid.services.write_ledger import WriteLedger
from kelid.services.reconnect import (BackoffPolicy, ConnectionLost, ConnState, ConnStatus, Scheduler,
                                      is_connection_loss, is_fatal)
from kelid.domain.paging import PAGE_ROWS, Deduper, Page, format_score
from kelid.services.client_factory import open_client
from kelid.services import stream_reads

DEFAULT_DATABASES = 16     # the Redis and Valkey default, used when the server will not tell us
TYPE_CODES = ("string", "hash", "list", "set", "zset", "stream")


@dataclass
class SessionInfo:
    product: str
    version: str
    protocol: int
    db: int
    dbsize: int
    databases: dict[int, int] = field(default_factory=dict)  # db index -> key count (INFO keyspace)
    db_count: int = 0        # how many databases the server has (0 = unknown: use what INFO keyspace shows)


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
                 opener=open_client, scheduler: Scheduler | None = None, policy: BackoffPolicy | None = None,
                 clock: Callable[[], float] = time.monotonic, rnd: Callable[[], float] = random.random,
                 audit: AuditSink | None = None, tunnel_opener=None, ssh_password_provider=None, host_key_verifier=None):
        self.profile = profile
        self._password_provider = password_provider
        self._opener = opener
        self._tunnel_opener = tunnel_opener          # None = the real SSH tunnel, imported when a profile needs one
        self._ssh_password_provider = ssh_password_provider     # hop index -> password or None
        self._host_key_verifier = host_key_verifier              # None = every unknown or changed host key is refused
        self._tunnel = None
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"kelid-{profile.name[:20]}")
        self._client = None
        self._closed = False
        self._lock = threading.Lock()
        self.info: SessionInfo | None = None
        self.log = CommandLog()
        self.gate = command_gate.CommandGate(write_enabled=True, pinned_scripts=scripts.digests())   # always writable, typed writes only (ADR-0024)
        self.log.guard = self.gate
        self.ledger = WriteLedger()
        self.audit: AuditSink = audit or NullAudit()
        self._connections = 0
        # reconnect state machine (T2.1)
        self._scheduler = scheduler
        self._policy = policy or BackoffPolicy()
        self._clock, self._rnd = clock, rnd
        self._state = ConnState.DISCONNECTED
        self._attempt = 0
        self._epoch = 0
        self._token = 0              # bumps to cancel a pending retry timer
        self._hb = 0                 # bumps to cancel the heartbeat chain
        self._error = ""
        self._retry_in: float | None = None
        self._subs: list[Callable[[ConnStatus], None]] = []

    # ---- public API: every method returns a Future ----------------------------
    def connect(self) -> Future:
        return self._submit_raw(self._connect)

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

    # streams: read only, every call bounded (V1-B)
    def stream_summary(self, key: bytes) -> Future:
        return self._submit(stream_reads.summary, self._exec, key)

    def stream_entries(self, key: bytes, lo: str = "", hi: str = "", older_than=None, newer_than=None) -> Future:
        return self._submit(stream_reads.entries, self._exec, key, lo, hi, older_than, newer_than)

    def stream_entry(self, key: bytes, sid) -> Future:
        return self._submit(stream_reads.entry, self._exec, key, sid)

    def stream_groups(self, key: bytes) -> Future:
        return self._submit(stream_reads.groups, self._exec, key)

    def stream_consumers(self, key: bytes, group: bytes) -> Future:
        return self._submit(stream_reads.consumers, self._exec, key, group)

    def stream_pending_summary(self, key: bytes, group: bytes) -> Future:
        return self._submit(stream_reads.pending_summary, self._exec, key, group)

    def stream_pending(self, key: bytes, group: bytes, start=None, consumer: bytes | None = None,
                       idle_ms: int = 0) -> Future:
        return self._submit(stream_reads.pending, self._exec, key, group, start, consumer, idle_ms)

    def switch_db(self, db: int) -> Future:
        return self._submit_raw(self._switch_db, db)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._pool.submit(self._close_client)
        except RuntimeError:
            pass
        self._token += 1
        self._hb += 1
        cancel = getattr(self._host_key_verifier, "cancel_pending", None)
        if callable(cancel):
            cancel()                    # an open "trust this SSH host?" prompt must not keep the worker waiting
        self._pool.shutdown(wait=False)
        self.log.close()

    # ---- worker-thread side ----------------------------------------------------
    def _submit(self, fn, *args) -> Future:
        """Guarded submit: reads fail fast while the connection is down, and a lost socket starts a reconnect."""
        return self._submit_raw(self._guarded, fn, *args)

    def _submit_raw(self, fn, *args) -> Future:
        try:
            return self._pool.submit(fn, *args)
        except RuntimeError:  # closed
            f: Future = Future()
            f.set_exception(RuntimeError("Session is closed"))
            return f

    def _guarded(self, fn, *args):
        if self._state is not ConnState.CONNECTED:
            raise ConnectionLost(f"Not connected ({self._state.value})", self._epoch)
        epoch = self._epoch
        try:
            return fn(*args)
        except command_gate.CommandNotAllowed:
            raise
        except BaseException as exc:
            if is_connection_loss(exc) and not isinstance(exc, ConnectionLost):
                self._on_loss(exc, epoch)
                raise ConnectionLost(str(exc), epoch) from exc
            raise

    # ---- connection state machine -----------------------------------------------------------
    @property
    def status(self) -> ConnStatus:
        return ConnStatus(self._state, self._attempt, self._retry_in, self._error, self._epoch, self._policy.max_attempts)

    @property
    def epoch(self) -> int:
        return self._epoch

    def subscribe_state(self, cb: Callable[[ConnStatus], None]) -> None:
        """cb(status) runs on the thread that changed the state (worker or timer thread): hop before touching UI."""
        self._subs.append(cb)

    def _set_state(self, state: ConnState, attempt: int = 0, error: str = "", retry_in: float | None = None) -> None:
        self._state, self._attempt, self._error, self._retry_in = state, attempt, error, retry_in
        st = self.status
        for cb in list(self._subs):
            try:
                cb(st)
            except Exception:
                pass

    def _start_heartbeat(self) -> None:
        if self._scheduler is None or not self._policy.heartbeat_s:
            return
        self._hb += 1
        self._beat_later(self._hb)

    def _beat_later(self, token: int) -> None:
        self._scheduler.post_delayed(int(self._policy.heartbeat_s * 1000), lambda: self._beat(token))   # type: ignore[union-attr]

    def _beat(self, token: int) -> None:
        if token != self._hb or self._closed or self._state is not ConnState.CONNECTED:
            return                                  # a new connection (or a loss) started its own chain
        self._submit(lambda: self._exec("PING"))    # guarded: a dead socket starts the reconnect
        self._beat_later(token)

    def _on_loss(self, exc: BaseException, epoch: int) -> None:
        """Worker thread. Ignore a loss reported by an older connection (a late failure after a reconnect)."""
        if self._closed or epoch != self._epoch or self._state is not ConnState.CONNECTED:
            return
        self._close_client()
        if self._scheduler is None:
            self._set_state(ConnState.STOPPED, 0, str(exc))
            return
        self.log.marker(f"-- connection lost: {type(exc).__name__}")
        self._plan_next(1, str(exc))

    def _plan_next(self, attempt: int, error: str) -> None:
        delay = self._policy.delay(attempt, self._rnd)
        self._token += 1
        token = self._token
        self._set_state(ConnState.RECONNECTING, attempt, error, delay)
        self._scheduler.post_delayed(int(delay * 1000), lambda: self._fire(token))   # type: ignore[union-attr]

    def _fire(self, token: int) -> None:
        if token != self._token or self._closed or self._state is not ConnState.RECONNECTING:
            return
        self._submit_raw(self._reconnect_attempt, token)

    def _reconnect_attempt(self, token: int) -> None:
        if token != self._token or self._closed or self._state is not ConnState.RECONNECTING:
            return
        attempt = self._attempt
        self.log.marker(f"-- reconnecting, attempt {attempt}")
        try:
            self._connect_inner()
        except BaseException as exc:
            if self._closed:
                return
            if is_fatal(exc) or not is_connection_loss(exc):
                self._set_state(ConnState.FAILED, attempt, str(exc))
            elif self._policy.max_attempts and attempt >= self._policy.max_attempts:
                self._set_state(ConnState.FAILED, attempt, str(exc))
            else:
                self._plan_next(attempt + 1, str(exc))
            return
        self._epoch += 1
        self._set_state(ConnState.CONNECTED)
        self._start_heartbeat()

    def retry_now(self) -> None:
        """Dial at once (from reconnecting, stopped or failed). The attempt counter restarts unless already retrying."""
        if self._closed or self._state in (ConnState.CONNECTED, ConnState.CONNECTING):
            return
        self._token += 1
        token = self._token
        attempt = self._attempt if self._state is ConnState.RECONNECTING and self._attempt else 1
        self._set_state(ConnState.RECONNECTING, attempt, self._error, 0.0)
        self._submit_raw(self._reconnect_attempt, token)

    def stop_reconnect(self) -> None:
        if self._state is ConnState.RECONNECTING:
            self._token += 1
            self._set_state(ConnState.STOPPED, self._attempt, self._error)

    # ---- writes (ADR-0019, -0021): typed, gated, never retried ------------------------------
    def write(self, cmd: WriteCommand) -> Future:
        """Send one typed write. Resolves to a WriteResult value; never raises for a refused or lost write."""
        return self._submit_raw(self._write, cmd)

    def verify(self, op_id: int) -> Future:
        """After an unknown outcome: read the key and say what is there. Never resubmits."""
        return self._submit(self._verify, op_id)

    def _write(self, cmd: WriteCommand) -> wr.WriteResult:
        op = self.ledger.new_op()
        result = self._write_inner(op, cmd)
        self.audit.record(audit_line(self.profile.name, self.profile.env, self.info.db if self.info else self.profile.db,
                                     cmd, op, type(result).__name__ + (":" + result.code if isinstance(result, wr.Rejected) else "")))
        return result

    def _write_inner(self, op: int, cmd: WriteCommand) -> wr.WriteResult:
        import redis

        if self._state is not ConnState.CONNECTED:
            return wr.NotSent(op, f"Not connected ({self._state.value})")
        steps = write_plan(cmd).steps
        epoch = self._epoch
        try:
            with self.log.write_op(op):
                reply = None
                for step in steps:
                    reply = self._run_step(step)
        except command_gate.CommandNotAllowed as exc:
            return wr.NotSent(op, str(exc))
        except redis.exceptions.ResponseError as exc:
            return wr.Rejected(op, wr.error_code(str(exc), type(exc).__name__), str(exc))
        except BaseException as exc:
            if not is_connection_loss(exc):
                raise
            sent = self.log.op_sent(op)
            self._on_loss(exc, epoch)
            if not sent:
                return wr.NotSent(op, f"Connection lost before the command was sent: {exc}")
            if not isinstance(cmd, Publish):             # nothing on the server says whether a message went out
                self.ledger.mark_unknown(op, cmd)
            return wr.OutcomeUnknown(op, epoch, str(exc))
        if isinstance(cmd, SetString) and cmd.mode == "create" and reply is None:
            return wr.Exists(op)
        if isinstance(cmd, StreamAdd):                     # nil: NOMKSTREAM and the stream is gone
            return wr.Missing(op) if reply is None else wr.EntryAdded(op, bytes(reply))
        if isinstance(cmd, StreamDelete):
            return wr.EntryDeleted(op, int(reply))
        if isinstance(cmd, Publish):
            return wr.Published(op, int(reply))
        if not isinstance(cmd, SetString):
            return self._script_result(op, reply, cmd)
        return wr.Applied(op)

    def _run_step(self, step: tuple):
        """One planned command. A pinned script goes by digest first; NOSCRIPT is answered once with the body."""
        import redis

        try:
            return self._exec(*step)
        except redis.exceptions.NoScriptError:
            body = scripts.body_for(bytes(step[1]).decode("ascii"))
            if body is None:
                raise
            return self._exec(b"EVAL", body, *step[2:])

    @staticmethod
    def _script_result(op: int, reply, cmd=None) -> wr.WriteResult:
        tag = bytes(reply[0]).decode("ascii", "replace") if reply else ""
        if tag == "nogroup":
            return wr.GroupMissing(op)
        if tag == "ok":
            if isinstance(cmd, StreamAck):
                return wr.AckDone(op, int(reply[1]), int(reply[2]))
            if isinstance(cmd, BulkDelete):
                return wr.BulkDone(op, int(reply[1]), int(reply[2]), int(reply[3]))
            if isinstance(cmd, (HashDelField, SetRemove, ZsetRemove, ListRemove)):
                return wr.Deleted(op, int(reply[1]))
            return wr.Applied(op)
        if tag == "exists":
            return wr.Exists(op)
        if tag == "changed":
            return wr.ListChanged(op, int(reply[1]))
        if tag == "present":
            return wr.Present(op)
        if tag == "fieldgone":
            return wr.FieldMissing(op)
        if tag == "missing":
            return wr.Missing(op)
        if tag == "wrongtype":
            return wr.WrongType(op, bytes(reply[1]).decode("ascii", "replace"))
        if tag == "conflict":
            return wr.Conflict(op, bytes(reply[1]) if reply[1] is not False else b"")
        return wr.Rejected(op, "OTHER", f"unexpected script reply {tag!r}")

    def _verify(self, op_id: int) -> str:
        """'matches_new' | 'matches_old' | 'different' (reads from the read allow-list only)."""
        cmd = self.ledger.get(op_id)
        if cmd is None:
            raise KeyError(f"operation {op_id} is not awaiting verification")
        import redis

        try:
            out = self._probe(cmd)
        except redis.exceptions.ResponseError:
            out = "different"                      # WRONGTYPE: someone put another type there
        self.ledger.resolve(op_id)
        return out

    def _string_is(self, key: bytes, want: bytes) -> bool:
        n = len(want)
        return int(self._exec("STRLEN", key)) == n and bytes(self._exec("GETRANGE", key, 0, max(n - 1, 0))) == want

    def _probe_key(self, cmd) -> str:
        x = self._exec

        def is_type(k: bytes) -> bool:
            return bool(int(x("EXISTS", k))) and x("TYPE", k) in (cmd.typ.encode(), cmd.typ)
        if isinstance(cmd, KeyDelete):
            return "matches_old" if is_type(cmd.key) else "matches_new" if not int(x("EXISTS", cmd.key)) else "different"
        if isinstance(cmd, KeyCopy):
            return "matches_new" if is_type(cmd.new_key) else "matches_old" if cmd.how == "nx" else "different"
        if isinstance(cmd, KeyRename):
            if not int(x("EXISTS", cmd.key)):
                return "matches_new" if is_type(cmd.new_key) else "different"
            return "matches_old" if is_type(cmd.key) else "different"
        if not is_type(cmd.key):
            return "different"
        pttl = int(x("PTTL", cmd.key))
        if cmd.how == "persist":
            return "matches_new" if pttl == -1 else "matches_old"
        if cmd.how == "at":
            return "matches_new" if pttl > 0 and abs(pttl - (cmd.ms - int(time.time() * 1000))) <= 2000 else "different"
        return "matches_new" if 0 < pttl <= cmd.ms + 1000 and pttl >= cmd.ms - 300_000 else "different"

    def _probe_list(self, cmd) -> str:
        x = self._exec
        if not int(x("EXISTS", cmd.key)):
            return "matches_new" if isinstance(cmd, ListRemove) and cmd.total == 1 else \
                "matches_old" if isinstance(cmd, CreateList) else "different"
        if x("TYPE", cmd.key) not in (b"list", "list"):
            return "different"
        n = int(x("LLEN", cmd.key))

        def at(i: int) -> bytes | None:
            v = x("LINDEX", cmd.key, i)
            return None if v is None else bytes(v)
        if isinstance(cmd, CreateList):
            if n != len(cmd.items):
                return "different"
            return "matches_new" if [bytes(v) for v in x("LRANGE", cmd.key, 0, -1)] == list(cmd.items) else "different"
        if isinstance(cmd, ListSet):
            if n != cmd.total:
                return "different"
            cur = at(cmd.index)
            return "matches_new" if cur == cmd.value else "matches_old" if cur == cmd.loaded else "different"
        if isinstance(cmd, ListRemove):
            if n == cmd.total - 1:
                return "matches_new"
            return "matches_old" if n == cmd.total and at(cmd.index) == cmd.loaded else "different"
        if isinstance(cmd, ListInsert):
            if n == cmd.total + 1:
                pos = cmd.index if cmd.where == "before" else cmd.index + 1
                return "matches_new" if at(pos) == cmd.value else "different"
            return "matches_old" if n == cmd.total and at(cmd.index) == cmd.loaded else "different"
        if cmd.total is None:                                                   # a push whose prior length is unknown
            return "different"
        end = 0 if cmd.side == "head" else -1
        if n == cmd.total + 1:
            return "matches_new" if at(end) == cmd.value else "different"
        return "matches_old" if n == cmd.total else "different"

    def _probe_stream(self, cmd) -> str:
        """'matches_new': the write shows on the server; 'matches_old': it does not; 'different': partly or unclear."""
        x = self._exec

        def entries(lo: bytes, hi: bytes, count: int, rev: bool = False) -> list:
            raw = x("XREVRANGE", cmd.key, hi, lo, "COUNT", count) if rev else x("XRANGE", cmd.key, lo, hi, "COUNT", count)
            return [(bytes(i), tuple(bytes(v) for v in flat)) for i, flat in raw]
        if isinstance(cmd, StreamDelete):
            return "matches_old" if entries(cmd.entry_id, cmd.entry_id, 1) else "matches_new"
        if isinstance(cmd, StreamAck):
            left = sum(1 for i, _, _ in cmd.rows if x("XPENDING", cmd.key, cmd.group, i, i, 1))
            return "matches_new" if not left else "matches_old" if left == len(cmd.rows) else "different"
        want = tuple(v for p in cmd.fields for v in p)
        if cmd.entry_id != b"*" and not cmd.entry_id.endswith(b"*"):
            found = entries(cmd.entry_id, cmd.entry_id, 1)
            return "matches_old" if not found else "matches_new" if found[0][1] == want else "different"
        newest = entries(cmd.after, b"+", 100, rev=True)               # an automatic ID: look for an equal entry since then
        return "matches_new" if any(f == want and i != cmd.after for i, f in newest) else "matches_old"

    def _probe(self, cmd) -> str:
        x = self._exec
        if isinstance(cmd, (StreamAdd, StreamDelete, StreamAck)):
            return self._probe_stream(cmd)
        if isinstance(cmd, (HashSetField, HashDelField)):
            if not int(x("EXISTS", cmd.key)):
                return "matches_new" if isinstance(cmd, HashDelField) else "different"
            if x("TYPE", cmd.key) not in (b"hash", "hash"):
                return "different"
            cur = x("HGET", cmd.key, cmd.field)
            cur = None if cur is None else bytes(cur)
            if isinstance(cmd, HashDelField):
                return "matches_new" if cur is None else "matches_old" if cur == cmd.loaded else "different"
            if cur == cmd.value:
                return "matches_new"
            return "matches_old" if cur == cmd.loaded else "different"
        if isinstance(cmd, (ListSet, ListRemove, ListInsert, ListPush, CreateList)):
            return self._probe_list(cmd)
        if isinstance(cmd, BulkDelete):
            return "different"                      # a batch is not re-checked key by key; the report says so
        if isinstance(cmd, (KeyDelete, KeyRename, KeyTtl, KeyCopy)):
            return self._probe_key(cmd)
        if isinstance(cmd, (SetAdd, SetRemove)):
            if not int(x("EXISTS", cmd.key)):
                return "matches_new" if isinstance(cmd, SetRemove) else "matches_old"
            if x("TYPE", cmd.key) not in (b"set", "set"):
                return "different"
            member = int(x("SISMEMBER", cmd.key, cmd.value if isinstance(cmd, SetAdd) else cmd.field))
            return "matches_new" if bool(member) == isinstance(cmd, SetAdd) else "matches_old"
        if isinstance(cmd, (ZsetAdd, ZsetSetScore, ZsetRemove)):
            if not int(x("EXISTS", cmd.key)):
                return "matches_new" if isinstance(cmd, ZsetRemove) else "different" if isinstance(cmd, ZsetSetScore) else "matches_old"
            if x("TYPE", cmd.key) not in (b"zset", "zset"):
                return "different"
            cur = x("ZSCORE", cmd.key, cmd.field)
            cur = None if cur is None else float(cur)
            if isinstance(cmd, ZsetRemove):
                return "matches_new" if cur is None else "matches_old" if cur == float(cmd.loaded) else "different"
            if isinstance(cmd, ZsetAdd):
                return "matches_old" if cur is None else "matches_new" if cur == float(cmd.value) else "different"
            if cur is None:
                return "different"
            return "matches_new" if cur == float(cmd.value) else "matches_old" if cur == float(cmd.loaded) else "different"
        if isinstance(cmd, (CreateSet, CreateZset)):
            if not int(x("EXISTS", cmd.key)):
                return "matches_old"
            want = "set" if isinstance(cmd, CreateSet) else "zset"
            n = len(cmd.members) if isinstance(cmd, CreateSet) else len(cmd.pairs)
            if x("TYPE", cmd.key) not in (want.encode(), want) or int(x("SCARD" if want == "set" else "ZCARD", cmd.key)) != n:
                return "different"
            if isinstance(cmd, CreateSet):
                ok = all(int(x("SISMEMBER", cmd.key, m)) for m in cmd.members)
            else:
                ok = True
                for m, sc in cmd.pairs:
                    got = x("ZSCORE", cmd.key, m)
                    ok = ok and got is not None and float(got) == float(sc)
            return "matches_new" if ok else "different"
        if isinstance(cmd, CreateHash):
            if not int(x("EXISTS", cmd.key)):
                return "matches_old"
            if x("TYPE", cmd.key) not in (b"hash", "hash") or int(x("HLEN", cmd.key)) != len(cmd.fields):
                return "different"
            for f, v in cmd.fields:
                got = x("HGET", cmd.key, f)
                if got is None or bytes(got) != v:
                    return "different"
            return "matches_new"
        old = cmd.loaded if isinstance(cmd, SaveString) else None     # None: the key did not exist
        if not int(x("EXISTS", cmd.key)):
            return "matches_old" if cmd.mode == "create" else "different"
        if self._string_is(cmd.key, cmd.value):
            return "matches_new"
        if old is not None and self._string_is(cmd.key, old):
            return "matches_old"
        return "different"

    def _gate(self, *args) -> None:
        """Gate check; a refusal is logged as blocked (never sent) and re-raised."""
        try:
            self.gate.check(args)
        except command_gate.CommandNotAllowed as exc:
            self.log.blocked(args, str(exc))
            raise

    def _exec(self, *args):
        self._gate(*args)
        return self._client.execute_command(*args)

    def _connect(self) -> SessionInfo:
        """First connect, or a manual retry after a failure: no automatic retries (the user sees the error)."""
        self._set_state(ConnState.CONNECTING)
        try:
            info = self._connect_inner()
        except BaseException as exc:
            self._set_state(ConnState.FAILED, 0, str(exc))
            raise
        self._epoch += 1
        self._set_state(ConnState.CONNECTED)
        self._start_heartbeat()
        return info

    def _connect_inner(self) -> SessionInfo:
        self._close_client()
        password = self._password_provider()
        self.log.add_secret(password)
        self._connections += 1
        self.log.marker(f"-- connection #{self._connections}  {self.profile.host}:{self.profile.port}  DB {self.profile.db}")
        endpoint = self._open_tunnel() if self.profile.ssh else None
        try:
            client, proto, product, version = (self._opener(self.profile, password, self.log, endpoint=endpoint)
                                               if endpoint else self._opener(self.profile, password, self.log))
        except BaseException:
            self._close_tunnel()                 # no tunnel is left open after a failed connect
            raise
        self._client = client
        callbacks = getattr(client, "response_callbacks", None)
        if callbacks is not None:                        # stream replies are parsed raw: redis-py drops
            for name in ("XRANGE", "XREVRANGE", "XPENDING"):      # duplicate field names (domain/streams.py)
                callbacks.pop(name, None)
        keyspace = self._keyspace()
        self.info = SessionInfo(product, version, proto, self.profile.db, int(self._exec("DBSIZE")),
                                keyspace, self._db_count(keyspace))
        return self.info

    def _db_count(self, keyspace: dict[int, int]) -> int:
        """How many databases the server has: CONFIG GET databases, 16 when that is denied, 1 in cluster mode."""
        try:
            cluster = self._exec("INFO", "cluster")
        except Exception as exc:
            if is_connection_loss(exc):
                raise
            cluster = None
        if isinstance(cluster, dict) and str(cluster.get("cluster_enabled", 0)) == "1":
            return 1                                  # cluster mode has database 0 only
        count = DEFAULT_DATABASES
        try:
            reply = self._exec("CONFIG", "GET", "databases")
            if isinstance(reply, dict):
                value = next(iter(reply.values()), None)
            else:
                value = reply[1] if reply and len(reply) >= 2 else None
            count = int(_text(value)) if value is not None else count
        except Exception as exc:
            if is_connection_loss(exc):
                raise
        count = max(count, 1)
        return max(count, self.profile.db + 1, max(keyspace, default=-1) + 1)    # never fewer than what exists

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
        previous = self.profile
        self.profile = replace(self.profile, db=db)
        try:
            self._connect_inner()
        except BaseException as exc:
            self.profile = previous                  # a failed switch must not leave the wrong db for a reconnect
            if is_connection_loss(exc):
                self._on_loss(exc, self._epoch)
            else:
                try:
                    self._connect_inner()            # the old client was closed: go back to the old database
                except BaseException:
                    self.info = None                 # could not go back either: callers must not trust the old info
            raise
        self._epoch += 1                             # the old connection's late failures must not count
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
            for r in out:                            # a dead socket must not be hidden as type "other"
                if isinstance(r, BaseException) and is_connection_loss(r):
                    raise r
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
        try:
            size = int(self._exec(SIZE_COMMANDS[typ], key)) if typ in SIZE_COMMANDS else 0
        except Exception as exc:                       # an ACL may deny XLEN and still allow XRANGE
            if typ != "stream" or "NOPERM" not in str(exc) and type(exc).__name__ != "NoPermissionError":
                raise
            size = -1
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
        else:
            return ValueData(key, typ, ttl, 0, [], [], missing=typ == "none")
        return ValueData(key, typ, ttl, size, cols, rows[:n], size > n or len(rows) > n,
                         missing=size == 0 and not rows)

    def _open_tunnel(self) -> tuple[str, int]:
        """Worker thread. Opens the SSH tunnel (one authentication, one host-key check) and watches it for loss."""
        opener = self._tunnel_opener
        if opener is None:
            from kelid.services.ssh_tunnel import open_tunnel as opener
        self.log.marker("-- SSH tunnel via " + " > ".join(f"{h.host}:{h.port}" for h in self.profile.ssh))
        tunnel = opener(self.profile.ssh, self.profile.host, self.profile.port,
                        password_for=self._ssh_password_provider, verifier=self._host_key_verifier,
                        connect_timeout=self.profile.connect_timeout)
        self._tunnel = tunnel
        epoch = self._epoch + 1                  # the epoch this connection gets once it is up

        def lost() -> None:                      # runs on the tunnel's thread: hop to the worker
            from kelid.services.ssh_errors import SshTunnelDropped
            self._submit_raw(self._on_loss, SshTunnelDropped("The SSH connection was lost."), epoch)
        tunnel.on_closed(lost)
        return tunnel.host, tunnel.port

    def tunnel_endpoint(self) -> tuple[str, int] | None:
        """127.0.0.1:<port> of the live tunnel, for the console to share, or None (no tunnel, or it is down).
        The session owns the tunnel: this never extends its life, so closing the session ends the console's path too."""
        t = self._tunnel
        return (t.host, t.port) if t is not None and t.alive else None

    def _close_tunnel(self) -> None:
        t, self._tunnel = self._tunnel, None
        if t is not None:
            try:
                t.close()
            except Exception:
                pass

    def _close_client(self) -> None:
        c, self._client = self._client, None
        if c is not None:
            try:
                c.close()
            except Exception:
                pass
        self._close_tunnel()
