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


def parse_dangerous(text: str) -> tuple[list[str], list[str]]:
    """The editor's text (one command per line; # starts a comment) -> (entries as "CONFIG SET", error messages).
    An entry is one or two words, because the console looks at the command name and the first argument only."""
    entries: list[str] = []
    errors: list[str] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        words = line.upper().split()
        if len(words) > 2:
            errors.append(f"Line {n}: at most two words (a command and its subcommand), not \"{line}\"")
        elif not all(w.isascii() and w.isprintable() for w in words):
            errors.append(f"Line {n}: use plain letters and digits")
        elif " ".join(words) not in entries:
            entries.append(" ".join(words))
    return entries, errors


def effective_dangerous(custom: list[str] | None) -> tuple[tuple[str, ...], ...]:
    """The list in force: the profile's own, or the default when it has none."""
    if custom is None:
        return DEFAULT_DANGEROUS
    return tuple(tuple(e.upper().split()) for e in custom if e.strip())


def dangerous_text(custom: list[str] | None) -> str:
    """What the editor shows: the profile's list, or the default one."""
    return "\n".join(" ".join(e) for e in effective_dangerous(custom))


# commands that take the connection over for good (a stream of pushes, a replication link): refused, with the reason
UNSUPPORTED = frozenset({"SUBSCRIBE", "PSUBSCRIBE", "SSUBSCRIBE", "MONITOR", "SYNC", "PSYNC"})

# commands that may wait on the server for a long time: allowed, and the console can Cancel them (FR-CLI-009)
BLOCKING = frozenset({"BLPOP", "BRPOP", "BLMOVE", "BRPOPLPUSH", "BLMPOP", "BRMPOP", "BZPOPMIN", "BZPOPMAX", "BZMPOP",
                      "WAIT", "WAITAOF"})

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
        return (f"{name} takes over the connection and never returns a single reply, so the console does not run it. "
                "Use the Pub/Sub or stream tools (planned) or redis-cli for it.")
    return ""


def is_blocking(args: list[bytes]) -> bool:
    """True when the command may wait on the server: the blocking pops, WAIT, and XREAD / XREADGROUP with BLOCK."""
    if not args:
        return False
    name = _word(args[0])
    if name in BLOCKING:
        return True
    return name in ("XREAD", "XREADGROUP") and any(_word(a) == "BLOCK" for a in args[1:])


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
