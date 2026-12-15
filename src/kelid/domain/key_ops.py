"""Pure parsing for the key operations: what the user types for a TTL (FR-KEY-017)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

HINT = ("Examples: 90 (seconds), 1500ms, 15m, 2h, 7d, 2026-12-31 18:30 (UTC), or none to remove the expiry.")
_REL = re.compile(r"^(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)?$", re.ASCII)
_ABS = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[ t](\d{2}):(\d{2})(?::(\d{2}))?)?$", re.ASCII)
_UNIT_MS = {"ms": 1, "s": 1000, "m": 60_000, "h": 3_600_000, "d": 86_400_000}
MAX_TTL_MS = 10 * 365 * 86_400_000


@dataclass(frozen=True)
class TtlChoice:
    how: str            # persist | in | at
    ms: int             # milliseconds from now (in), unix milliseconds (at), 0 (persist)
    summary: str


def parse_ttl(text: str, now_ms: int) -> TtlChoice | str:
    """A TtlChoice, or the reason the text cannot be used."""
    t = text.strip().lower()
    if not t:
        return "Enter a duration or a date. " + HINT
    if t in ("none", "persist", "never", "remove"):
        return TtlChoice("persist", 0, "The key will never expire.")
    m = _REL.match(t)
    if m:
        ms = int(float(m.group(1)) * _UNIT_MS[m.group(2) or "s"])
        if ms <= 0:
            return "The time must be more than zero."
        if ms > MAX_TTL_MS:
            return "That is more than ten years."
        return TtlChoice("in", ms, f"The key will expire in {_human(ms)}.")
    m = _ABS.match(t)
    if m:
        y, mo, d, h, mi, s = (int(x) if x else 0 for x in m.groups())
        try:
            at = int(datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc).timestamp() * 1000)
        except ValueError:
            return "That date does not exist."
        if at <= now_ms:
            return "That time is in the past; the key would be deleted at once."
        if at - now_ms > MAX_TTL_MS:
            return "That is more than ten years away."
        shown = datetime.fromtimestamp(at / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        return TtlChoice("at", at, f"The key will expire at {shown} UTC (in {_human(at - now_ms)}).")
    return "Not understood. " + HINT


def _human(ms: int) -> str:
    s = ms / 1000
    for limit, unit, div in ((60, "s", 1), (3600, "min", 60), (86400, "h", 3600)):
        if s < limit:
            v = s / div
            return f"{v:.0f} {unit}" if v >= 10 or v == int(v) else f"{v:.1f} {unit}"
    return f"{s / 86400:.1f} days"
