"""Lossless editing of a string value (FR-VAL-005, -015, ADR-0022). Pure, bytes in and bytes out.

Two ways to edit, both exact: the text view (strict UTF-8, only when the text re-encodes to the same
bytes and has nothing a Qt text widget may rewrite) and the raw-bytes view (redis-cli style escapes
\\xNN, which can express every byte). A decoded view such as JSON is never saved from: it is read-only.
"""
from __future__ import annotations


# characters a QPlainTextEdit may rewrite on the way out (line separators, NBSP), plus NUL and CR
TEXT_UNSAFE = frozenset("\x00\r   \x85")


class EscapeError(ValueError):
    pass


def text_edit_blocker(data: bytes) -> str:
    """'' when the value can be edited as text, else the reason it needs the raw-bytes editor."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "The value is not valid UTF-8, so a text edit could change bytes you did not touch."
    if text.encode("utf-8") != data:
        return "The value does not survive a text round trip."
    bad = sorted({c for c in text if c in TEXT_UNSAFE})
    if bad:
        names = ", ".join(f"U+{ord(c):04X}" for c in bad)
        return f"The value contains characters a text box can rewrite ({names}); use the raw-bytes editor."
    return ""


def to_escaped(data: bytes) -> str:
    """ASCII-only escapes (\\xNN for every byte outside printable ASCII), so no text widget can rewrite anything."""
    out = []
    for b in data:
        if b == 0x5C:
            out.append("\\\\")
        elif b == 0x22:
            out.append('\\"')
        elif b == 0x0A:
            out.append("\\n")
        elif b == 0x0D:
            out.append("\\r")
        elif b == 0x09:
            out.append("\\t")
        elif 0x20 <= b < 0x7F:
            out.append(chr(b))
        else:
            out.append(f"\\x{b:02x}")
    return "".join(out)


def from_escaped(text: str) -> bytes:
    """Inverse of to_escaped. Raises EscapeError on a bad escape, naming the position."""
    out = bytearray()
    i, n = 0, len(text)
    simple = {"\\": b"\\", '"': b'"', "n": b"\n", "r": b"\r", "t": b"\t"}
    while i < n:
        ch = text[i]
        if ch != "\\":
            out += ch.encode("utf-8")
            i += 1
            continue
        if i + 1 >= n:
            raise EscapeError(f"Dangling backslash at position {i}")
        nxt = text[i + 1]
        if nxt in simple:
            out += simple[nxt]
            i += 2
        elif nxt == "x":
            hexpart = text[i + 2:i + 4]
            if len(hexpart) != 2 or any(c not in "0123456789abcdefABCDEF" for c in hexpart):
                raise EscapeError(f"\\x needs two hex digits at position {i}")
            out.append(int(hexpart, 16))
            i += 4
        else:
            raise EscapeError(f"Unknown escape \\{nxt} at position {i}")
    return bytes(out)


def byte_summary(old: bytes, new: bytes) -> dict:
    """Byte-level difference: sizes, the changed middle region, and how many bytes differ in place."""
    p = 0
    while p < min(len(old), len(new)) and old[p] == new[p]:
        p += 1
    s = 0
    while s < min(len(old), len(new)) - p and old[len(old) - 1 - s] == new[len(new) - 1 - s]:
        s += 1
    return {"old_size": len(old), "new_size": len(new), "first_diff": p if old != new else None,
            "removed": len(old) - p - s, "added": len(new) - p - s, "identical": old == new}


def show_bytes(data: bytes) -> str:
    """For people to read (diff, conflict panes): text as text, quotes and backslashes untouched; only
    control characters and invalid UTF-8 bytes appear as \\xNN. Not for editing: it is not reversible."""
    out = []
    for ch in data.decode("utf-8", "surrogateescape"):
        o = ord(ch)
        if ch in "\n\t":
            out.append(ch)
        elif o < 0x20 or o == 0x7F:
            out.append(f"\\x{o:02x}")
        elif 0xDC80 <= o <= 0xDCFF:
            out.append(f"\\x{o - 0xDC00:02x}")
        else:
            out.append(ch)
    return "".join(out)


def text_diff(old: bytes, new: bytes, context: int = 2, max_lines: int = 400) -> list[str]:
    """Unified diff of the two values as text (control and undecodable bytes shown as \\xNN); capped for display."""
    import difflib

    a = show_bytes(old).split("\n")
    b = show_bytes(new).split("\n")
    lines = list(difflib.unified_diff(a, b, "stored (loaded)", "your edit", lineterm="", n=context))
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"… (+{len(lines) - max_lines} more diff lines)"]
    return lines
