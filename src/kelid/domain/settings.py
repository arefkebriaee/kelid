"""App-wide settings (FR-PREF-001, -005). Qt-free; a bad value falls back to its default, never to an error."""
from __future__ import annotations

from dataclasses import asdict, dataclass

SCAN_COUNT_MIN, SCAN_COUNT_MAX = 100, 10_000
FOLD_LEVEL_MAX = 10                  # 0 = unlimited
SEPARATORS_MAX = 5


@dataclass(frozen=True)
class Settings:
    key_separator: str = ":"         # one or more characters; each one splits a key name into folders
    last_part_only: bool = True      # a key under its folder shows only the rest of its name
    max_fold_level: int = 0          # most folders on top of each other; 0 = unlimited
    scan_count: int = 1000           # COUNT of each SCAN call
    flat_view: bool = False          # no folders at all

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        d, out = cls(), {}
        sep = data.get("key_separator")
        if isinstance(sep, str) and not separator_problem(sep):
            out["key_separator"] = sep
        for name in ("last_part_only", "flat_view"):
            if isinstance(data.get(name), bool):
                out[name] = data[name]
        for name, low, high in (("max_fold_level", 0, FOLD_LEVEL_MAX), ("scan_count", SCAN_COUNT_MIN, SCAN_COUNT_MAX)):
            v = data.get(name)
            if type(v) is int and low <= v <= high:
                out[name] = v
        return cls(**{**d.to_dict(), **out})


def separator_problem(text: str) -> str:
    """Why `text` cannot be the key separator, or "" if it can."""
    if not text:
        return "Enter at least one character for the key separator."
    if len(text) > SEPARATORS_MAX:
        return f"Use at most {SEPARATORS_MAX} separator characters."
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return "The key separator is not valid text."
    return ""
