"""Small display formatting helpers shared by presenters (pure)."""
from __future__ import annotations

import time


def show_bytes(b: bytes) -> str:
    return b.decode("utf-8", "backslashreplace")


def age_text(recent: str, old: str, then: float, now: float, stale_after: float) -> tuple[str, bool]:
    """'Last scanned 14:02:11' while fresh, 'Scanned 12 min ago' after 5 minutes (hours after 90). Returns (text, stale)."""
    age = max(0.0, now - then)
    if age < 300:
        return f"{recent} {time.strftime('%H:%M:%S', time.localtime(then))}", False
    if age < 5400:
        return f"{old} {int(age // 60)} min ago", age >= stale_after
    return f"{old} {int(age // 3600)} h ago", age >= stale_after


def full_time(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def human_size(n: int) -> str:
    return f"{n:,} B" if n < 1024 else f"{n / 1024:,.1f} KiB" if n < 1 << 20 else f"{n / (1 << 20):,.1f} MiB"


def describe_ttl(ttl: int) -> str:
    if ttl < 0:
        return "no TTL"
    d, r = divmod(ttl, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    parts = [f"{d}d {h}h"] if d else [f"{h}h {m}m"] if h else [f"{m}m {s}s"] if m else [f"{s}s"]
    return f"TTL {parts[0]}"
