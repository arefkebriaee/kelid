"""Paging helpers for collection viewers: de-duplication of SCAN-family results and exact scores."""
from __future__ import annotations

import math
from dataclasses import dataclass

PAGE_ROWS = 500
MAX_CACHED_ROWS = 100_000      # collection rows kept in memory (the Deduper needs them all)


@dataclass
class Page:
    rows: list[list[bytes]]
    next_cursor: int | None        # None when the collection is exhausted
    total: int | None = None


class Deduper:
    """HSCAN/SSCAN may return a member more than once (Redis docs); keep the first sighting."""

    def __init__(self) -> None:
        self._seen: set[bytes] = set()

    def filter(self, rows: list[list[bytes]]) -> list[list[bytes]]:
        out = []
        for r in rows:
            k = bytes(r[0])
            if k not in self._seen:
                self._seen.add(k)
                out.append(r)
        return out

    def __len__(self) -> int:
        return len(self._seen)


def format_score(raw: bytes | str | float | int) -> bytes:
    """Score exactly as the server prints it. RESP2 gives bytes (kept verbatim); RESP3 gives a float,
    rendered with the same shortest round-trip rules the server uses (%.17g style, no exponent
    for integers below 1e17)."""
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw)
    if isinstance(raw, str):
        return raw.encode()
    if isinstance(raw, int):
        return str(raw).encode()
    if raw != raw:
        return b"nan"
    if raw in (float("inf"), float("-inf")):
        return b"inf" if raw > 0 else b"-inf"
    if raw == int(raw) and abs(raw) < 1e17:
        return b"-0" if raw == 0 and math.copysign(1, raw) < 0 else str(int(raw)).encode()
    return repr(raw).encode()


def filter_rows(rows: list[list[bytes]], needle: str) -> list[int]:
    """Indices of rows whose displayed (escaped) text contains ``needle`` (case-insensitive)."""
    from kelid.domain.decoders import escape_bytes
    n = needle.casefold()
    if not n:
        return list(range(len(rows)))
    return [i for i, r in enumerate(rows) if any(n in escape_bytes(c).casefold() for c in r)]
