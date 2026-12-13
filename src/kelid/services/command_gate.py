"""Read allow-list (06-mvp-plan CommandGate). Every command a Session sends passes through here."""
from __future__ import annotations

ALLOWED = frozenset({
    "PING", "INFO", "DBSIZE", "SCAN", "TYPE", "TTL", "PTTL", "EXISTS", "SELECT", "HELLO",
    # value reads (bounded by the caller: GETRANGE / COUNT / ranges)
    "STRLEN", "GETRANGE", "HLEN", "HSCAN", "LLEN", "LRANGE", "SCARD", "SSCAN", "ZCARD", "ZRANGE",
    "XLEN", "XRANGE",
})


class CommandNotAllowed(Exception):
    pass


def check(command: str) -> None:
    if command.upper() not in ALLOWED:
        raise CommandNotAllowed(f"{command.upper()} is not allowed: Kelid is read-only in this version")
