"""The console's own connection (FR-CLI-001, -009, -012): any command, on a connection and a worker thread of its own, so
SELECT / MULTI / WATCH / CLIENT SETNAME never touch the browser's connection and a slow command never freezes it.

Policy lives above this class (danger guard, unsupported commands); this class sends what it is given, never twice.
Replies come back as raw values. Only this file and the session may send commands (test_architecture).
"""
from __future__ import annotations

import socket
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from kelid.domain.command_log import mask_args
from kelid.domain.profile import ConnectionProfile
from kelid.services.audit_log import AuditSink, NullAudit, audit_line
from kelid.services.client_factory import open_client
from kelid.services.connection_tester import classify_error
from kelid.services.reconnect import is_connection_loss


@dataclass(frozen=True)
class ConsoleResult:
    kind: str                 # reply | error (the server said no, text verbatim) | lost (outcome unknown) | cancelled | notsent
    reply: object = None
    text: str = ""
    ms: float = 0.0
    notice: str = ""          # said before the reply: the connection was re-made, so session state was reset


class _Observer:
    """Reports to the shared command log; has no guard, because the console is allowed to send anything."""
    guard = None

    def __init__(self, log):
        self._log = log

    def begin(self, args):
        return self._log.begin(args)

    def end(self, token, ok, error=""):
        self._log.end(token, ok, error)

    def sent(self, token):
        self._log.sent(token)

    def blocked(self, args, reason):
        self._log.blocked(args, reason)


import redis as _redis

_SERVER_ERRORS = (_redis.exceptions.ResponseError, _redis.exceptions.AuthenticationError)   # an answer, not a lost connection


def _verbatim(exc: BaseException) -> str:
    """The server's error text as sent: redis-py strips the code of the errors it knows (ERR ...), the code is put back."""
    text, code = str(exc), getattr(exc, "status_code", None)
    return f"{code} {text}" if code and text != code and not text.startswith(code + " ") else text


@dataclass(frozen=True)
class _Audited:
    """What the audit line shows for a console command: its name and first argument, masked; never a value."""
    key: bytes
    field: bytes
    mode: str = "console"
    value: bytes = b""


class ConsoleSession:
    def __init__(self, profile: ConnectionProfile, password_provider: Callable[[], str | None], log,
                 opener=open_client, audit: AuditSink | None = None,
                 endpoint_provider: Callable[[], tuple[str, int] | None] | None = None):
        self.profile, self._password, self._log, self._opener = profile, password_provider, log, opener
        self.audit: AuditSink = audit or NullAudit()
        self._endpoint_provider = endpoint_provider      # the session's tunnel, for a profile with an SSH hop
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"kelid-console-{profile.name[:12]}")
        self._client = None
        self._closed = False
        self._lock = threading.Lock()
        self._ops = 0
        self.db = profile.db
        self.connected = False
        self._sock = None                  # the socket of the last round trip: a different one means a new connection
        self._waiting = False              # a blocking command is waiting on the server: Cancel may close its socket
        self._cancelled = False

    # ---- public: every call returns a Future -------------------------------------------------------
    def run(self, args: list[bytes], blocking: bool = False) -> Future:
        return self._submit(self._run, list(args), blocking)

    def cancel(self) -> bool:
        """Stop a blocking command that is waiting: the connection is closed, so the server forgets the wait and does not run
        the command. True when there was something to cancel. Session state (SELECT, MULTI ...) is reset by the next reconnect."""
        with self._lock:
            sock = self._sock if self._waiting else None
            if sock is None:
                return False
            self._cancelled = True
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        return True

    def size_of(self, probe: list[bytes]) -> Future:
        """Run a size command (SCARD, HLEN ...) before a whole-collection read; the value, or None when it cannot be told."""
        return self._submit(self._size_of, list(probe))

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._pool.submit(self._drop)
        except RuntimeError:
            pass
        self._pool.shutdown(wait=False)

    # ---- worker thread --------------------------------------------------------------------------------
    def _submit(self, fn, *args) -> Future:
        try:
            return self._pool.submit(fn, *args)
        except RuntimeError:
            f: Future = Future()
            f.set_result(ConsoleResult("notsent", text="The console is closed."))
            return f

    def _ensure(self) -> str:
        """'' when connected, else why not."""
        if self._client is not None:
            return ""
        endpoint = None
        if self.profile.ssh:
            # never dial the Redis host directly, around the tunnel: use the session's tunnel, or do not connect at all
            endpoint = self._endpoint_provider() if self._endpoint_provider else None
            if endpoint is None:
                return ("Could not connect: the SSH tunnel is not open. Reconnect the server in the main window, "
                        "then run the command again.")
        try:
            pw = self._password()
            self._log.add_secret(pw)
            self._log.marker(f"-- console connection  {self.profile.host}:{self.profile.port}  DB {self.profile.db}")
            self._client, _proto, _product, _version = (
                self._opener(self.profile, pw, _Observer(self._log), endpoint=endpoint) if endpoint
                else self._opener(self.profile, pw, _Observer(self._log)))
        except BaseException as exc:
            self._client = None
            return "Could not connect: " + classify_error(exc)[1]
        self.db, self.connected = self.profile.db, True
        return ""

    def _drop(self) -> None:
        client, self._client, self.connected, self._sock = self._client, None, False, None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def _roundtrip(self, args: list[bytes], blocking: bool = False):
        """(reply, reconnected). redis-py re-makes a dead idle connection before it sends, so a changed socket is how we know."""
        conn = self._client.connection_pool.get_connection()
        try:
            conn.send_command(*args)
            sock, prev, self._sock = conn._sock, self._sock, conn._sock
            if blocking:
                self._wait_begin(sock)
            return conn.read_response(), (prev is not None and sock is not prev)
        except _SERVER_ERRORS:
            raise                          # the server answered: the stream is in step and the session state is kept
        except BaseException:
            try:
                conn.disconnect()          # after a failure the stream may be out of step: never reuse it
            except Exception:
                pass
            raise
        finally:
            if blocking:
                self._wait_end(conn)
            self._client.connection_pool.release(conn)

    def _wait_begin(self, sock) -> None:
        """A blocking command may wait longer than the command timeout; only Cancel (or the command's own timeout) ends it."""
        with self._lock:
            self._waiting, self._cancelled = True, False
        sock.settimeout(None)

    def _wait_end(self, conn) -> None:
        with self._lock:
            self._waiting = False
        try:
            if conn._sock is not None:
                conn._sock.settimeout(self.profile.command_timeout)
        except Exception:
            pass

    def _run(self, args: list[bytes], blocking: bool = False) -> ConsoleResult:
        why = self._ensure()
        if why:
            return ConsoleResult("notsent", text=why)
        t0 = time.perf_counter()
        try:
            reply, again = self._roundtrip(args, blocking)
            notice = self._reconnected() if again else ""
            result = ConsoleResult("reply", reply, "", (time.perf_counter() - t0) * 1000, notice)
        except _SERVER_ERRORS as exc:
            result = ConsoleResult("error", None, _verbatim(exc), (time.perf_counter() - t0) * 1000)
        except BaseException as exc:
            if not is_connection_loss(exc):
                raise
            cancelled = self._cancelled
            self._cancelled = False
            self._drop()
            self._sock = None
            if cancelled:
                result = ConsoleResult("cancelled", None, "Cancelled. The connection was closed, so the server drops the wait as soon as it sees that. "
                                       "An element that arrived in that instant may still have been taken. The next command reconnects; SELECT, MULTI and WATCH state is reset.",
                                       (time.perf_counter() - t0) * 1000)
                self._audit(args, result)
                return result
            result = ConsoleResult("lost", None, f"Connection lost: {exc}. The command may or may not have been applied and "
                                   "will not be sent again. The next command reconnects; SELECT, MULTI and WATCH state is reset.",
                                   (time.perf_counter() - t0) * 1000)
        if result.kind == "reply" and args[0].upper() == b"SELECT" and len(args) == 2 and args[1].isdigit():
            self.db = int(args[1])
        self._audit(args, result)
        return result

    def _reconnected(self) -> str:
        self.db = self.profile.db
        return ("The console reconnected: SELECT, MULTI, WATCH and CLIENT SETNAME state from before was reset "
                f"(database {self.db}).")

    def _size_of(self, probe: list[bytes]):
        if self._ensure():
            return None
        try:
            n, _again = self._roundtrip(probe)
            return int(n) if isinstance(n, int) else None
        except _SERVER_ERRORS:
            return None
        except BaseException as exc:
            if not is_connection_loss(exc):
                raise
            self._drop()
            return None

    def _audit(self, args: list[bytes], result: ConsoleResult) -> None:
        self._ops += 1
        masked = mask_args(args)
        first = masked[1] if len(masked) > 1 else b""
        self.audit.record(audit_line(self.profile.name, self.profile.env, self.db, _Audited(first, masked[0]), self._ops,
                                     result.kind))
