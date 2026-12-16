"""Command-line parsing identical to redis-cli's (FR-CLI-002): a port of sdssplitargs. Pure, bytes only.

Double quotes understand \\n \\r \\t \\b \\a, \\xNN and \\<any char>; single quotes understand only \\'. A closing quote must
be followed by a space or the end of the line. An unbalanced quote is an error (redis-cli says "Invalid argument(s)").
"""
from __future__ import annotations

_SPACE = b" \t\n\v\f\r"
_HEX = b"0123456789abcdefABCDEF"
_ESC = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b", ord("a"): b"\a"}
_END = b" \n\r\t\0"            # characters that end an unquoted argument


class ParseError(ValueError):
    pass


def split_args(line: bytes) -> list[bytes]:
    """Split one input line into the argument vector redis-cli would send. Raises ParseError when it would refuse."""
    out: list[bytes] = []
    i, n = 0, len(line)
    while True:
        while i < n and line[i] in _SPACE:
            i += 1
        if i >= n:
            return out
        cur = bytearray()
        inq = insq = done = False
        while not done:
            c = line[i] if i < n else None
            if inq:
                if c == 0x5C and i + 1 < n and line[i + 1] == ord("x") and i + 3 < n and line[i + 2] in _HEX and line[i + 3] in _HEX:
                    cur.append(int(line[i + 2:i + 4], 16))
                    i += 3
                elif c == 0x5C and i + 1 < n:
                    i += 1
                    cur += _ESC.get(line[i], bytes([line[i]]))
                elif c == 0x22:
                    if i + 1 < n and line[i + 1] not in _SPACE:
                        raise ParseError("Invalid argument(s): a closing quote must be followed by a space")
                    done = True
                elif c is None:
                    raise ParseError("Invalid argument(s): unbalanced double quote")
                else:
                    cur.append(c)
            elif insq:
                if c == 0x5C and i + 1 < n and line[i + 1] == 0x27:
                    i += 1
                    cur.append(0x27)
                elif c == 0x27:
                    if i + 1 < n and line[i + 1] not in _SPACE:
                        raise ParseError("Invalid argument(s): a closing quote must be followed by a space")
                    done = True
                elif c is None:
                    raise ParseError("Invalid argument(s): unbalanced single quote")
                else:
                    cur.append(c)
            else:
                if c is None or c in _END:
                    done = True
                elif c == 0x22:
                    inq = True
                elif c == 0x27:
                    insq = True
                else:
                    cur.append(c)
            if i < n:
                i += 1
        out.append(bytes(cur))


_PLAIN = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_:.*/-+<>=?[]{}@#%^&;,!$~")


def join_args(args) -> str:
    """One input line that ``split_args`` turns back into the same arguments (history, "copy as redis-cli")."""
    from kelid.domain.command_log import escape_arg

    out = []
    for a in args:
        b = bytes(a)
        out.append(b.decode("ascii") if b and all(c in _PLAIN for c in b) else f'"{escape_arg(b)}"')
    return " ".join(out)
