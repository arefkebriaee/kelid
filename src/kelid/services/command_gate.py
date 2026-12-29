"""Command gate (ADR-0017). Every command a Session sends passes through here, and the transport
checks the same policy again (`check_wire`) so redis-py's own MULTI / EXEC / WATCH cannot bypass it.

Policy: the read allow-list always; the typed-write registry only while writing is enabled; anything
else is refused on every profile (fail closed). Arbitrary EVAL is never allowed; EVALSHA only for
pinned script digests (``pinned_scripts``, empty until the write executor registers them).
"""
from __future__ import annotations

import hashlib
import threading

ALLOWED = frozenset({
    "PING", "INFO", "DBSIZE", "SCAN", "TYPE", "TTL", "PTTL", "EXISTS",
    # value reads (bounded by the caller: GETRANGE / COUNT / ranges)
    "STRLEN", "GETRANGE", "HLEN", "HSCAN", "HGET", "LLEN", "LRANGE", "SCARD", "SSCAN", "ZCARD", "ZRANGE",
    "XLEN", "XRANGE", "XREVRANGE", "XINFO", "XPENDING",        # streams, limited further by _check_shape
})

# The typed writes of Release 2 (create and edit). Named here, usable only while writing is enabled.
# Rename / delete / TTL edit (R2-A rest) are added with their slice.
WRITE_ALLOWED = frozenset({
    "SET", "HSET", "HDEL", "LPUSH", "RPUSH", "LINSERT", "LSET", "LREM", "SADD", "SREM", "ZADD", "ZREM",
    "XADD", "XDEL", "PUBLISH",        # stream and Pub/Sub writes (V1-B, V1-C), shapes limited by _check_write_shape
    "WATCH", "UNWATCH", "MULTI", "EXEC", "DISCARD",
    "EVALSHA", "EVAL",               # only for a pinned script, see CommandGate.check
    # reads the compare-and-set path needs
    "GET", "LINDEX", "ZSCORE", "SISMEMBER",
})

# Connection setup that redis-py sends by itself; these change the connection, not data.
HANDSHAKE = frozenset({"HELLO", "AUTH", "SELECT", "CLIENT"})
_CLIENT_SUBS = frozenset({"SETNAME", "SETINFO", "ID", "MAINT_NOTIFICATIONS"})   # setup only, redis-py 8 sends the last


class CommandNotAllowed(Exception):
    pass


def _name(a) -> str:
    """Upper-cased command name; redis-py sends some as one word with a subcommand ("CLIENT SETINFO")."""
    return (a.decode("utf-8", "replace") if isinstance(a, (bytes, bytearray)) else str(a)).upper().split(" ", 1)[0]


def _sub(args) -> str:
    first = args[0].decode("utf-8", "replace") if isinstance(args[0], (bytes, bytearray)) else str(args[0])
    if " " in first.strip():
        return first.split()[1].upper()
    return _name(args[1]) if len(args) > 1 else ""


def _check_shape(name: str, args) -> None:
    """Stream reads are allowed only in their bounded forms (ADR-0017)."""
    if name in ("XRANGE", "XREVRANGE"):
        if len(args) != 6 or _name_exact(args[4]) != "count":
            raise CommandNotAllowed(f"{name} is allowed only with a COUNT limit")
    elif name == "XINFO":
        sub = _name_exact(args[1]) if len(args) > 1 else ""
        if not ((sub in ("stream", "groups") and len(args) == 3) or (sub == "consumers" and len(args) == 4)):
            raise CommandNotAllowed("XINFO is allowed only for STREAM, GROUPS and CONSUMERS")
    elif name == "XPENDING" and len(args) > 3:            # three arguments is the summary form
        rest = list(args[3:])
        if _name_exact(rest[0]) == "idle":
            rest = rest[2:]
        if len(rest) not in (3, 4) or not str(rest[2] if not isinstance(rest[2], bytes) else rest[2].decode()).isdigit():
            raise CommandNotAllowed("XPENDING is allowed only with a count limit")


def _check_write_shape(name: str, args) -> None:
    """XADD never creates a stream, XDEL removes one entry per command, PUBLISH is channel and message."""
    if name == "XADD" and (len(args) < 6 or _name_exact(args[2]) != "nomkstream"):
        raise CommandNotAllowed("XADD is allowed only with NOMKSTREAM")
    if name in ("XDEL", "PUBLISH") and len(args) != 3:
        raise CommandNotAllowed(f"{name} is allowed only with two arguments")


def check(command: str) -> None:
    """The read-only check (module level, kept for callers that have no Session)."""
    if command.upper() not in ALLOWED:
        raise CommandNotAllowed(f"{command.upper()} is not allowed: Kelid is read-only in this version")


class CommandGate:
    def __init__(self, write_enabled: bool = False, pinned_scripts: frozenset[str] = frozenset()):
        self._lock = threading.Lock()
        self._write = write_enabled
        self.pinned_scripts = frozenset(pinned_scripts)

    @property
    def write_enabled(self) -> bool:
        return self._write

    def set_write_enabled(self, on: bool) -> None:
        with self._lock:
            self._write = bool(on)

    def check(self, args) -> None:
        """Raise CommandNotAllowed unless the command may be sent right now."""
        name = _name(args[0])
        if name in ALLOWED:
            _check_shape(name, args)
            return
        if self._write and name in WRITE_ALLOWED:
            _check_write_shape(name, args)
            if name == "EVALSHA" and (len(args) < 2 or _name_exact(args[1]) not in self.pinned_scripts):
                raise CommandNotAllowed("EVALSHA is allowed only for a pinned script")
            if name == "EVAL" and (len(args) < 2 or not isinstance(args[1], (bytes, bytearray))
                                   or hashlib.sha1(bytes(args[1])).hexdigest() not in self.pinned_scripts):
                raise CommandNotAllowed("EVAL is allowed only for a pinned script")
            return
        if name in WRITE_ALLOWED:
            raise CommandNotAllowed(f"{name} is not allowed: this server is open read-only")
        if name == "CONFIG" and [_name_exact(a) for a in args] == ["config", "get", "databases"]:
            return                                    # the one read of server config Kelid makes: how many databases exist
        raise CommandNotAllowed(f"{name} is not allowed: Kelid does not send this command")

    def check_wire(self, args) -> None:
        """The same policy at the transport, plus the connection-setup commands redis-py sends itself."""
        name = _name(args[0])
        if name in HANDSHAKE:
            if name == "CLIENT" and _sub(args) not in _CLIENT_SUBS:
                raise CommandNotAllowed("CLIENT is allowed only for connection setup subcommands")
            return
        self.check(args)


PUBSUB_ALLOWED = frozenset({"SUBSCRIBE", "PSUBSCRIBE", "UNSUBSCRIBE", "PUNSUBSCRIBE", "PING"})


class PubSubGate:
    """The policy of a Pub/Sub connection (V1-C): subscribe, unsubscribe and PING, nothing else. PUBLISH is refused, and
    these names stay out of ALLOWED so the browser's connection can never enter subscriber mode."""

    def check(self, args) -> None:
        name = _name(args[0])
        if name not in PUBSUB_ALLOWED:
            raise CommandNotAllowed(f"{name} is not allowed on the Pub/Sub connection")

    def check_wire(self, args) -> None:
        name = _name(args[0])
        if name in HANDSHAKE and (name != "CLIENT" or _sub(args) in _CLIENT_SUBS):
            return
        self.check(args)


def _name_exact(a) -> str:
    return a.decode("ascii", "replace").lower() if isinstance(a, (bytes, bytearray)) else str(a).lower()
