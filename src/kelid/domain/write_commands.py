"""Typed write commands and the plan that preview, executor, log and audit share (ADR-0019). Pure, bytes only.

R2-A0 carries the first command, SetString, in its create / overwrite forms. Compare-and-set saves, the
collection commands and rename / delete / TTL edit arrive with their slices.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from kelid.domain.command_log import redact


@dataclass(frozen=True)
class SetString:
    key: bytes
    value: bytes
    mode: str = "create"            # create: SET ... NX (never overwrites) | overwrite: SET (replaces, drops the TTL)
    ttl_ms: int | None = None       # optional expiry, sent in the same command

    def __post_init__(self):
        if not isinstance(self.key, bytes) or not isinstance(self.value, bytes):
            raise TypeError("key and value must be bytes")
        if self.mode not in ("create", "overwrite"):
            raise ValueError(f"unknown mode {self.mode!r}")
        if self.ttl_ms is not None and self.ttl_ms <= 0:
            raise ValueError("ttl_ms must be positive")


WriteCommand = SetString


@dataclass(frozen=True)
class WritePlan:
    steps: tuple[tuple[bytes, ...], ...]     # the exact commands, as sent
    summary: str                             # one line for the dialog title
    destructive: bool                        # needs the destructive-action confirmation (SAFE-006)

    def lines(self) -> list[str]:
        """The commands as they will be sent, escaped and truncated for display (secrets masked)."""
        out = []
        for s in self.steps:
            name, shown = redact(s)
            out.append(" ".join([name, *(f'"{a}"' for a in shown)]))
        return out


def plan(cmd: WriteCommand) -> WritePlan:
    if isinstance(cmd, SetString):
        step = [b"SET", cmd.key, cmd.value]
        if cmd.ttl_ms is not None:
            step += [b"PX", str(cmd.ttl_ms).encode()]
        if cmd.mode == "create":
            step.append(b"NX")
            return WritePlan((tuple(step),), "Create string key (fails if it exists)", False)
        return WritePlan((tuple(step),), "Overwrite string key (replaces the value and removes any TTL)", True)
    raise TypeError(f"no plan for {type(cmd).__name__}")


def key_of(cmd: WriteCommand) -> bytes:
    return cmd.key


def digest(value: bytes) -> str:
    """Short SHA-256 of a value, for the audit line (never the value itself)."""
    return hashlib.sha256(value).hexdigest()[:16]
