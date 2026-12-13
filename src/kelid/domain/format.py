"""Small display formatting helpers shared by presenters (pure)."""
from __future__ import annotations


def show_bytes(b: bytes) -> str:
    return b.decode("utf-8", "backslashreplace")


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
