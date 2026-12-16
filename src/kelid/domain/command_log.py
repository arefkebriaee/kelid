"""Command log entries and their safe display form (FR-LOG-001, -002, -005). Pure and Qt-free.

Arguments are redacted, escaped and truncated *before* they are stored, so a copied line can never
contain a secret and one huge argument cannot exhaust memory.
"""
from __future__ import annotations

from dataclasses import dataclass

MASK = "******"
MAX_ARG_CHARS = 256
MAX_ARGS = 32
SECRET_CONFIG = {"requirepass", "masterauth", "masteruser"}
_SAFE = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_:.*/-+<>=?[]{}@#%^&;,!$~")


@dataclass
class LogEntry:
    seq: int
    ts: float                       # wall clock seconds
    command: str                    # upper-cased command name; for a marker, its text
    args: tuple[str, ...]           # masked, escaped and truncated display strings
    status: str                     # pending | ok | error | blocked | info | unknown (write sent, reply lost)
    duration_ms: float | None = None
    error: str = ""
    op_id: int | None = None        # set on entries of a typed write operation (ADR-0021)
    origin: str = "read"
    sent: bool = False              # the command was fully written to the socket (set by the transport)


def _to_bytes(a) -> bytes:
    if isinstance(a, (bytes, bytearray, memoryview)):
        return bytes(a)
    return str(a).encode("utf-8", "surrogateescape")


def escape_arg(b: bytes) -> str:
    """redis-cli style escapes: \\xNN for non-printable or invalid UTF-8 bytes, \\\\ and \\" escaped."""
    out = []
    for ch in b.decode("utf-8", "surrogateescape"):
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif o < 0x20 or o == 0x7F:
            out.append(f"\\x{o:02x}")
        elif 0xDC80 <= o <= 0xDCFF:
            out.append(f"\\x{o - 0xDC00:02x}")
        else:
            out.append(ch)
    return "".join(out)


def _show(b: bytes) -> str:
    s = escape_arg(b[:MAX_ARG_CHARS * 4])
    if len(b) > MAX_ARG_CHARS or len(s) > MAX_ARG_CHARS:
        return s[:MAX_ARG_CHARS] + f"…(+{max(len(b) - MAX_ARG_CHARS, 1)} bytes)"
    return s


def _secret_flags(cmd: str, rest: list[bytes]) -> list[bool]:
    """Which arguments after the command name hold a secret (AUTH, HELLO ... AUTH, CONFIG SET requirepass, ACL SETUSER ...)."""
    masked = [False] * len(rest)
    low = [a.lower() for a in rest]
    if cmd == "AUTH":
        masked = [True] * len(rest)
    elif cmd in ("HELLO", "MIGRATE"):
        for i, a in enumerate(low):
            if a == b"auth":
                for j in (i + 1, i + 2):
                    if j < len(rest):
                        masked[j] = True
            elif a == b"auth2":
                for j in (i + 1, i + 2):
                    if j < len(rest):
                        masked[j] = True
    elif cmd == "CONFIG" and len(low) >= 3 and low[0] == b"set":
        for i in range(1, len(low) - 1):
            if low[i].decode("utf-8", "replace") in SECRET_CONFIG:
                masked[i + 1] = True
    elif cmd == "ACL" and low and low[0] == b"setuser":
        for i, a in enumerate(rest):
            if a[:1] in (b">", b"#", b"<", b"!"):
                masked[i] = True
    return masked


def mask_args(args, secrets: frozenset[bytes] = frozenset()) -> list[bytes]:
    """The whole argument vector with every secret replaced by ****** and nothing else cut (console history, FR-CLI-003)."""
    raw = [_to_bytes(a) for a in args]
    if not raw:
        return []
    flags = _secret_flags(raw[0].decode("utf-8", "replace").upper(), raw[1:])
    return [raw[0], *(MASK.encode() if m or any(x and x in a for x in secrets) else a for a, m in zip(raw[1:], flags))]


def redact(args, secrets: frozenset[bytes] = frozenset()) -> tuple[str, tuple[str, ...]]:
    """(COMMAND, display args) with every secret replaced by ******."""
    raw = [_to_bytes(a) for a in args]
    if not raw:
        return "", ()
    cmd = raw[0].decode("utf-8", "replace").upper()
    rest = raw[1:]
    masked = _secret_flags(cmd, rest)
    out = []
    for a, m in zip(rest, masked):
        if m or any(s and s in a for s in secrets):       # the backstop catches a password anywhere
            out.append(MASK)
        else:
            out.append(_show(a))
    if len(out) > MAX_ARGS:
        extra = len(out) - MAX_ARGS
        out = out[:MAX_ARGS] + [f"…(+{extra} args)"]
    return cmd, tuple(out)


def _quote(a: str) -> str:
    if a == MASK or (a and all(c in _SAFE for c in a)):
        return a
    return f'"{a}"'


def format_redis_cli(entry: LogEntry) -> str:
    return " ".join([entry.command, *(_quote(a) for a in entry.args)])
