"""Dangerous-command guard for the console (FR-CLI-007, SAFE-010) and the unbounded-read warning (SAFE-007). Pure.

The list is data: a tuple of upper-case word tuples. ("CONFIG", "SET") matches CONFIG SET ...; ("FLUSHALL",) matches
the command alone. The default list follows the PRD; a profile may carry its own (SAFE-010, slice E2).
"""
from __future__ import annotations

DEFAULT_DANGEROUS: tuple[tuple[str, ...], ...] = (
    ("FLUSHALL",), ("FLUSHDB",), ("KEYS",), ("DEBUG",), ("SHUTDOWN",), ("SWAPDB",),
    ("SCRIPT", "FLUSH"), ("FUNCTION", "FLUSH"), ("CONFIG", "SET"), ("CONFIG", "REWRITE"),
    ("CLUSTER", "FAILOVER"), ("CLUSTER", "RESET"), ("REPLICAOF",), ("SLAVEOF",),
    ("ACL", "SETUSER"), ("ACL", "DELUSER"), ("ACL", "LOAD"), ("ACL", "SAVE"),
)

# commands that would park or take over the console's connection; refused until slice E2 (FR-CLI-009)
UNSUPPORTED = frozenset({"SUBSCRIBE", "PSUBSCRIBE", "SSUBSCRIBE", "MONITOR", "SYNC", "PSYNC",
                         "BLPOP", "BRPOP", "BLMOVE", "BRPOPLPUSH", "BLMPOP", "BRMPOP", "BZPOPMIN", "BZPOPMAX", "BZMPOP"})

UNBOUNDED_LIMIT = 10_000       # items above which reading a whole collection from the console is warned about


def _word(b: bytes) -> str:
    return b.decode("ascii", "replace").upper()


def dangerous_match(args: list[bytes], dangerous=DEFAULT_DANGEROUS) -> str:
    """The matching list entry as text ("CONFIG SET"), or "" when the command is not on the list."""
    if not args:
        return ""
    words = [_word(a) for a in args[:2]]
    for entry in dangerous:
        if tuple(words[:len(entry)]) == entry:
            return " ".join(entry)
    return ""


def guard_level(env: str, matched: str) -> str:
    """'' (send), 'confirm' (plain confirmation, stage) or 'typed' (type the profile name, prod)."""
    if not matched:
        return ""
    return "typed" if env == "prod" else "confirm" if env == "stage" else ""


def unsupported_reason(args: list[bytes]) -> str:
    if not args:
        return ""
    name = _word(args[0])
    if name in UNSUPPORTED:
        return (f"{name} holds the console's connection until it returns, so it is not available yet. "
                "Blocking and subscription commands arrive with the next console slice.")
    if name in ("XREAD", "XREADGROUP") and any(_word(a) == "BLOCK" for a in args[1:]):
        return "XREAD with BLOCK waits on the console's connection, so it is not available yet."
    return ""


def unbounded_probe(args: list[bytes]) -> list[bytes] | None:
    """The size command to run before a whole-collection read (SMEMBERS, HGETALL, LRANGE 0 -1 ...), or None."""
    if len(args) < 2:
        return None
    name = _word(args[0])
    if name == "SMEMBERS" and len(args) == 2:
        return [b"SCARD", args[1]]
    if name in ("HGETALL", "HKEYS", "HVALS") and len(args) == 2:
        return [b"HLEN", args[1]]
    if name == "LRANGE" and len(args) == 4 and args[2] == b"0" and args[3] == b"-1":
        return [b"LLEN", args[1]]
    if name in ("ZRANGE", "ZRANGEBYSCORE", "ZREVRANGE") and len(args) >= 4 and args[2] == b"0" and args[3] == b"-1":
        return [b"ZCARD", args[1]]
    return None
