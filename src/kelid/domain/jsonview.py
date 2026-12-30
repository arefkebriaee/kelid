"""Pure JSON formatting for the value viewer (no Qt, no I/O).

The pretty-printer writes number tokens exactly as stored (``12345678901234567890`` and ``1.10`` are
never turned into float/int), keeps object key order and keeps duplicate keys. Nothing is repaired:
invalid input is reported with a line and column, and the caller shows the original text.
"""
from __future__ import annotations

import codecs
import json
import re
from dataclasses import dataclass, field

MAX_JSON_BYTES = 2 << 20      # larger values are not parsed (the UI thread must stay responsive)
MAX_DEPTH = 200               # deeper nesting is refused
MAX_PRETTY_CHARS = 2 << 20    # same budget as the text view


@dataclass(frozen=True)
class JsonError:
    msg: str
    line: int
    col: int
    offset: int


@dataclass(frozen=True)
class JsonResult:
    ok: bool
    text: str                         # pretty text when ok; "" otherwise (the caller shows the original)
    error: JsonError | None = None
    partial: bool = False             # the input was only a prefix of the value
    truncated: bool = False           # the pretty output was cut at MAX_PRETTY_CHARS
    summary: str = ""                 # "object, 3 keys" / "array, 12 items" / "string" ...
    notes: frozenset[str] = field(default_factory=frozenset)
    # notes: duplicate-keys, bom, empty, too-large, bad-utf8, depth, non-finite


class _Num(str):
    """A number token kept as its original text."""


class _Obj(list):
    """An object as an ordered list of (key, value) pairs; duplicates are kept."""


_NON_FINITE = re.compile(r"(?<![\w\"])(?:NaN|-?Infinity)(?![\w\"])")


class _Depth(Exception):
    pass


def _string(s: str) -> str:
    try:
        s.encode("utf-8")
    except UnicodeEncodeError:        # lone surrogates from \ud800-style escapes
        return json.dumps(s, ensure_ascii=True)
    return json.dumps(s, ensure_ascii=False)


def _emit(v: object, indent: int, level: int, out: list[str], mini: bool) -> None:
    if level > MAX_DEPTH:
        raise _Depth
    if isinstance(v, _Obj):
        if not v:
            out.append("{}")
            return
        out.append("{")
        for i, (k, x) in enumerate(v):
            if i:
                out.append(",")
            if not mini:
                out.append("\n" + " " * (indent * (level + 1)))
            out.append(_string(k))
            out.append(":" if mini else ": ")
            _emit(x, indent, level + 1, out, mini)
        out.append("" if mini else "\n" + " " * (indent * level))
        out.append("}")
    elif isinstance(v, list):
        if not v:
            out.append("[]")
            return
        out.append("[")
        for i, x in enumerate(v):
            if i:
                out.append(",")
            if not mini:
                out.append("\n" + " " * (indent * (level + 1)))
            _emit(x, indent, level + 1, out, mini)
        out.append("" if mini else "\n" + " " * (indent * level))
        out.append("]")
    elif isinstance(v, _Num):
        out.append(str(v))
    elif isinstance(v, str):
        out.append(_string(v))
    elif v is True:
        out.append("true")
    elif v is False:
        out.append("false")
    else:
        out.append("null")


def _summary(v: object) -> str:
    if isinstance(v, _Obj):
        return f"object, {len(v):,} key{'' if len(v) == 1 else 's'}"
    if isinstance(v, list):
        return f"array, {len(v):,} item{'' if len(v) == 1 else 's'}"
    if isinstance(v, _Num):
        return "number"
    if isinstance(v, str):
        return "string"
    return "boolean" if isinstance(v, bool) else "null"


def _line_col(text: str, pos: int) -> tuple[int, int]:
    line = text.count("\n", 0, pos) + 1
    return line, pos - (text.rfind("\n", 0, pos) + 1) + 1


_TOKEN = re.compile(r'"(?:[^"\\]+|\\.)*"|[{}\[\],:]|[^\s{}\[\],:"]+')


def reindent(text: str, indent: int = 2, minify: bool = False) -> str:
    """Lay out valid JSON again, copying every token exactly as written: only whitespace changes (FR-VAL-022).

    Call it only on text that ``format_json`` accepted.
    """
    tokens = _TOKEN.findall(text)
    out: list[str] = []
    level = 0
    for i, t in enumerate(tokens):
        if t in ("}", "]"):
            level -= 1
            if not minify and tokens[i - 1] not in ("{", "["):
                out.append("\n" + " " * (indent * level))
            out.append(t)
            continue
        out.append(t if t != ":" or minify else ": ")
        if t in ("{", "["):
            level += 1
            if not minify and tokens[i + 1] not in ("}", "]"):
                out.append("\n" + " " * (indent * level))
        elif t == "," and not minify:
            out.append("\n" + " " * (indent * level))
    return "".join(out)


def format_json(data: bytes, *, complete: bool, indent: int = 2, minify: bool = False) -> JsonResult:
    """Validate and format ``data``. ``complete`` is False when only a prefix of the value is loaded."""
    if not data:
        return JsonResult(False, "", notes=frozenset({"empty"}))
    notes: set[str] = set()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
        notes.add("bom")
    try:                                              # a chunk may end inside a multibyte character
        text = codecs.getincrementaldecoder("utf-8")("strict").decode(data, final=complete)
    except UnicodeDecodeError as e:
        notes.add("bad-utf8")
        return JsonResult(False, "", JsonError("not valid UTF-8", 1, 1, e.start), not complete, notes=frozenset(notes))
    if not complete:
        return JsonResult(False, "", partial=True, notes=frozenset(notes))
    if len(data) > MAX_JSON_BYTES:
        notes.add("too-large")
        return JsonResult(False, "", notes=frozenset(notes))

    dup = False

    def pairs(items: list) -> _Obj:
        nonlocal dup
        if not dup and len({k for k, _ in items}) != len(items):
            dup = True
        return _Obj(items)

    def constant(name: str):
        raise ValueError(name)

    dec = json.JSONDecoder(object_pairs_hook=pairs, parse_int=_Num, parse_float=_Num, parse_constant=constant)
    try:
        value = dec.decode(text)
    except json.JSONDecodeError as e:
        return JsonResult(False, "", JsonError(e.msg, e.lineno, e.colno, e.pos), notes=frozenset(notes))
    except RecursionError:
        notes.add("depth")
        return JsonResult(False, "", JsonError("nesting is too deep", 1, 1, 0), notes=frozenset(notes))
    except ValueError as e:                           # NaN / Infinity / -Infinity
        m = _NON_FINITE.search(text)
        pos = m.start() if m else 0
        line, col = _line_col(text, pos)
        notes.add("non-finite")
        return JsonResult(False, "", JsonError(f"{e} is not valid JSON", line, col, pos), notes=frozenset(notes))
    out: list[str] = []
    try:
        _emit(value, indent, 0, out, minify)
    except (_Depth, RecursionError):
        notes.add("depth")
        return JsonResult(False, "", JsonError(f"nesting is deeper than {MAX_DEPTH} levels", 1, 1, 0),
                          notes=frozenset(notes))
    pretty = "".join(out)
    truncated = len(pretty) > MAX_PRETTY_CHARS
    if dup:
        notes.add("duplicate-keys")
    return JsonResult(True, pretty[:MAX_PRETTY_CHARS], truncated=truncated, summary=_summary(value),
                      notes=frozenset(notes))
