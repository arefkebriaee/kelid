"""Value decoders: pure, Qt-free views over stored bytes (FR-VAL-001..005, -014, -016, -021).

A decoder is a *view*, never a conversion: nothing here can write back, and a failure is a
value (DecodeResult.ok == False), never an exception. Invalid bytes are shown as \\xNN escapes,
never as U+FFFD, and nothing is ever executed or interpreted as markup.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

ENCODINGS = ("utf-8", "windows-1256", "windows-1252", "latin-1", "utf-16-le", "utf-16-be", "cp437")
HEX_ROW = 16
TEXT_RENDER_CAP = 2 << 20      # characters shown by the text views; more would stall the widget

# Characters that are invisible or change direction; shown as <U+XXXX> on request (FR-VAL-014).
INVISIBLES = {
    0x200B: "ZWSP", 0x200C: "ZWNJ", 0x200D: "ZWJ", 0x200E: "LRM", 0x200F: "RLM", 0x061C: "ALM",
    0x202A: "LRE", 0x202B: "RLE", 0x202C: "PDF", 0x202D: "LRO", 0x202E: "RLO",
    0x2066: "LRI", 0x2067: "RLI", 0x2068: "FSI", 0x2069: "PDI", 0xFEFF: "BOM", 0x00AD: "SHY",
}
BIDI_CONTROLS = frozenset(c for c in INVISIBLES if c in
                          (0x200E, 0x200F, 0x061C, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
                           0x2066, 0x2067, 0x2068, 0x2069))

_KEEP = {0x09, 0x0A}           # tab and newline stay as they are in the escaped views
_CTRL = {c: f"\\x{c:02x}" for c in list(range(0x20)) + [0x7F] if c not in _KEEP}
_INVIS_TABLE = {c: f"<{n} U+{c:04X}>" for c, n in INVISIBLES.items()}
_NAME_TABLE = {**{c: f"\\x{c:02x}" for c in [*range(0x20), 0x7F]}, **{c: f"<{INVISIBLES[c]} U+{c:04X}>" for c in BIDI_CONTROLS}}
_BIDI_TABLE = {c: f"<{INVISIBLES[c]} U+{c:04X}>" for c in BIDI_CONTROLS}
_SPACE_TABLE = {0x20: "·", 0x09: "→\t", 0x0A: "↵\n", 0x0D: "␍", 0x00: "␀"}


@dataclass(frozen=True)
class DecodeOptions:
    encoding: str = "utf-8"
    show_invisible: bool = False
    hex_start: int = 0
    hex_rows: int = 4096          # rows of 16 bytes rendered per window


@dataclass(frozen=True)
class DecodeResult:
    text: str
    ok: bool = True               # False: some bytes could not be decoded (shown as escapes)
    note: str = ""
    flags: frozenset = field(default_factory=frozenset)   # e.g. {"bidi-controls", "invisible"}


class Decoder(Protocol):
    id: str
    label: str

    def decode(self, data: bytes, opts: DecodeOptions) -> DecodeResult: ...


def escape_bytes(data: bytes) -> str:
    """UTF-8 text where every undecodable byte is \\xNN and control characters are visible."""
    return data.decode("utf-8", "backslashreplace").translate(_CTRL)


def escape_name(data: bytes) -> str:
    """A key or field name for display: invalid UTF-8 as \\xNN, control characters and bidi controls made visible.
    (ZWNJ/ZWJ stay as they are: Persian names need them.)"""
    return data.decode("utf-8", "backslashreplace").translate(_NAME_TABLE)


def reveal_bidi(text: str) -> str:
    """Make bidi controls visible (they can reorder neighbouring text, e.g. 'file<RLO>gpj.exe' reads 'fileexe.jpg')."""
    return text.translate(_BIDI_TABLE)


def bidi_flags(text: str) -> frozenset:
    flags = set()
    if any(ord(c) in BIDI_CONTROLS for c in text):
        flags.add("bidi-controls")
    if any(ord(c) in INVISIBLES for c in text):
        flags.add("invisible")
    return frozenset(flags)


def reveal_invisible(text: str) -> str:
    """Make ZWNJ/ZWJ/bidi controls, spaces, tabs and line ends visible (FR-VAL-014)."""
    return text.translate({**_SPACE_TABLE, **_INVIS_TABLE})


def _finish(text: str, ok: bool, note: str, opts: DecodeOptions) -> DecodeResult:
    flags = bidi_flags(text)
    if len(text) > TEXT_RENDER_CAP:
        text, note = text[:TEXT_RENDER_CAP], (note + " " if note else "") + "Text view cut at 2M characters."
    if opts.show_invisible:
        text = reveal_invisible(text)
    return DecodeResult(text, ok, note, flags)


class RawDecoder:
    id, label = "raw", "Raw"

    def decode(self, data: bytes, opts: DecodeOptions) -> DecodeResult:
        try:
            ok = _is_utf8(data)
            return _finish(escape_bytes(data), ok, "" if ok else "Contains bytes that are not valid UTF-8 (shown as \\xNN).", opts)
        except Exception as e:                       # a decoder never raises
            return DecodeResult(f"<decoder error: {e}>", False, str(e))


class TextDecoder:
    id, label = "text", "Text"

    def decode(self, data: bytes, opts: DecodeOptions) -> DecodeResult:
        enc = opts.encoding.lower()
        try:
            try:
                text, ok = data.decode(enc), True
            except UnicodeDecodeError:
                text, ok = data.decode(enc, "backslashreplace").translate(_CTRL), False
            except LookupError:
                return DecodeResult(escape_bytes(data), False, f"Unknown encoding {opts.encoding}.")
            note = "" if ok else f"Some bytes are not valid {opts.encoding} (shown as \\xNN)."
            return _finish(text.translate(_CTRL) if ok else text, ok, note, opts)
        except Exception as e:
            return DecodeResult(f"<decoder error: {e}>", False, str(e))


class HexDecoder:
    id, label = "hex", "Hex"

    def decode(self, data: bytes, opts: DecodeOptions) -> DecodeResult:
        try:
            start = max(0, opts.hex_start - opts.hex_start % HEX_ROW)
            end = min(len(data), start + opts.hex_rows * HEX_ROW)
            lines = []
            for off in range(start, end, HEX_ROW):
                row = data[off:off + HEX_ROW]
                hx = " ".join(f"{b:02x}" for b in row[:8]) + "  " + " ".join(f"{b:02x}" for b in row[8:])
                ascii_ = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in row)
                lines.append(f"{off:08x}:  {hx:<49} |{ascii_}|")
            note = f"Bytes 0x{start:x}-0x{max(end - 1, 0):x} of {len(data):,}" if data else "0 bytes"
            return DecodeResult("\n".join(lines), True, note)
        except Exception as e:
            return DecodeResult(f"<decoder error: {e}>", False, str(e))


def _is_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def is_binary(data: bytes) -> bool:
    """True when the bytes are not valid UTF-8 or contain NUL/most control characters."""
    if not _is_utf8(data):
        return True
    return any(c < 0x20 and c not in (0x09, 0x0A, 0x0D) for c in data[:65536])


REGISTRY: dict[str, Decoder] = {d.id: d for d in (RawDecoder(), TextDecoder(), HexDecoder())}
