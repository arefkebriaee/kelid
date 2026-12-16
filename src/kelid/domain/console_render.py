"""Render a console reply as text, formatted like redis-cli or raw like ``redis-cli --raw`` (FR-CLI-001, -010). Pure.

Replies are the Python values redis-py returns for RESP2 and RESP3: bytes, int, float, bool, None, list, dict (map),
set. Binary data is shown with visible escapes; very large replies are cut and say how much was left out.
"""
from __future__ import annotations

from dataclasses import dataclass

from kelid.domain.command_log import escape_arg

MAX_BULK = 64 * 1024            # bytes of one bulk string shown
MAX_LINES = 5000                # lines of one reply shown
FULL_BULK = 16 * 1024 * 1024    # "show all": the most bytes of one bulk string, still bounded so the window survives
FULL_LINES = 200_000            # "show all": the most lines
STATUS = frozenset({b"OK", b"QUEUED", b"PONG"})   # redis-py gives a status reply as bytes, so only these are told apart


@dataclass(frozen=True)
class Rendered:
    text: str
    truncated: bool = False
    size: int = 0               # bytes of bulk data in the whole reply


def _shown(b: bytes, limit: int) -> tuple[str, int]:
    """Escaped text of a bulk string, and how many bytes were left out."""
    if len(b) > limit:
        return escape_arg(b[:limit]), len(b) - limit
    return escape_arg(b), 0


def _size(v) -> int:
    if isinstance(v, (bytes, bytearray)):
        return len(v)
    if isinstance(v, (list, tuple, set, frozenset)):
        return sum(_size(x) for x in v)
    if isinstance(v, dict):
        return sum(_size(k) + _size(x) for k, x in v.items())
    return 0


def _fmt(v, cut: list[int]) -> list[str]:
    if v is None:
        return ["(nil)"]
    if isinstance(v, bool):
        return ["(true)" if v else "(false)"]
    if isinstance(v, int):
        return [f"(integer) {v}"]
    if isinstance(v, float):
        return [f"(double) {v!r}" if v == v and v not in (float("inf"), float("-inf")) else f"(double) {v}"]
    if isinstance(v, (bytes, bytearray)):
        b = bytes(v)
        if b in STATUS:
            return [b.decode("ascii")]
        text, rest = _shown(b, cut[2])
        if rest:
            cut[0] += rest
            return [f'"{text}"…(+{rest:,} bytes not shown, {len(b):,} bytes in all)']
        return [f'"{text}"']
    if isinstance(v, (list, tuple)):
        if not v:
            return ["(empty array)"]
        return _items(list(v), lambda i, w: f"{i + 1:>{w}}) ", cut)
    if isinstance(v, (set, frozenset)):
        if not v:
            return ["(empty set)"]
        return _items(sorted(v, key=repr), lambda i, w: f"{i + 1:>{w}}~ ", cut)
    if isinstance(v, dict):
        if not v:
            return ["(empty hash)"]
        out: list[str] = []
        w = len(str(len(v)))
        for i, (k, x) in enumerate(v.items()):
            head = f"{i + 1:>{w}}# "
            key, val = _fmt(k, cut), _fmt(x, cut)
            if isinstance(x, (list, tuple, set, frozenset, dict)) and x:       # redis-cli puts a container on the lines below
                lines = [*key[:-1], key[-1] + " => ", *val]
            else:
                lines = [*key[:-1], key[-1] + " => " + val[0], *val[1:]]
            out += _indent(head, lines)
            if len(out) > cut[3]:
                cut[1] = 1
                break
        return out
    return [f"(unknown) {v!r}"]


def _indent(head: str, lines: list[str]) -> list[str]:
    pad = " " * len(head)
    return [head + lines[0], *(pad + x for x in lines[1:])]


def _items(items: list, head, cut: list[int]) -> list[str]:
    out: list[str] = []
    w = len(str(len(items)))
    for i, x in enumerate(items):
        out += _indent(head(i, w), _fmt(x, cut))
        if len(out) > cut[3]:
            cut[1] = 1
            break
    return out


def _raw_text(b: bytes) -> str:
    """Text as ``--raw`` prints it, but with visible escapes for invalid UTF-8 and control characters other than newline and tab."""
    out = []
    for ch in b.decode("utf-8", "surrogateescape"):
        o = ord(ch)
        if 0xDC80 <= o <= 0xDCFF:
            out.append(f"\\x{o - 0xDC00:02x}")
        elif (o < 0x20 and ch not in "\n\t") or o == 0x7F:
            out.append(f"\\x{o:02x}")
        else:
            out.append(ch)
    return "".join(out)


def _raw(v, out: list[str], cut: list[int]) -> None:
    if v is None:
        out.append("")
    elif isinstance(v, bool):
        out.append("1" if v else "0")
    elif isinstance(v, (int, float)):
        out.append(str(v))
    elif isinstance(v, (bytes, bytearray)):
        b = bytes(v)
        shown = b[:cut[2]]
        text = _raw_text(shown)
        if len(b) > cut[2]:
            cut[0] += len(b) - cut[2]
            text += f"…(+{len(b) - cut[2]:,} bytes not shown, {len(b):,} bytes in all)"
        out += text.split("\n")
    elif isinstance(v, dict):
        for k, x in v.items():
            _raw(k, out, cut)
            _raw(x, out, cut)
    elif isinstance(v, (list, tuple, set, frozenset)):
        for x in (sorted(v, key=repr) if isinstance(v, (set, frozenset)) else v):
            _raw(x, out, cut)
            if len(out) > cut[3]:
                cut[1] = 1
                return
    else:
        out.append(repr(v))


def render(reply, raw: bool = False, full: bool = False) -> Rendered:
    """full=True lifts the default cut to the larger FULL_* limits (the "show all" action); it is still bounded."""
    max_bulk, max_lines = (FULL_BULK, FULL_LINES) if full else (MAX_BULK, MAX_LINES)
    cut = [0, 0, max_bulk, max_lines]  # bytes left out of bulk strings, lines left out, then the two limits
    if raw:
        lines: list[str] = []
        _raw(reply, lines, cut)
    else:
        lines = _fmt(reply, cut)
    clipped = len(lines) > max_lines
    if clipped:
        lines = lines[:max_lines]
    truncated = bool(cut[0] or cut[1] or clipped)
    if truncated and (cut[1] or clipped):
        lines.append(f"…(the reply has more than {max_lines:,} lines; the rest is not shown)")
    return Rendered("\n".join(lines), truncated, _size(reply))
