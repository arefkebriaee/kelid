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


@dataclass(frozen=True)
class SaveString:
    """Replace a string's value only if it still equals what the user loaded; the TTL is kept (FR-STR-002, -003)."""
    key: bytes
    loaded: bytes
    value: bytes                    # the edited value
    mode = "save"

    def __post_init__(self):
        if not all(isinstance(x, bytes) for x in (self.key, self.loaded, self.value)):
            raise TypeError("key, loaded and value must be bytes")


WriteCommand = SetString | SaveString


@dataclass(frozen=True)
class WritePlan:
    steps: tuple[tuple[bytes, ...], ...]     # the exact commands, as sent
    summary: str                             # one line for the dialog title
    destructive: bool                        # needs the destructive-action confirmation (SAFE-006)
    note: str = ""                           # plain-language meaning of a scripted step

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
    if isinstance(cmd, SaveString):
        from kelid.domain.scripts import SET_STRING_CAS, sha1   # the one pinned script (ADR-0020)
        step = (b"EVALSHA", sha1(SET_STRING_CAS).encode(), b"1", cmd.key, hashlib.sha1(cmd.loaded).hexdigest().encode(), cmd.value)
        return WritePlan((step,), "Save string value",  False,
                         "Runs the pinned compare-and-set script: SET key <new value> KEEPTTL, only if the stored "
                         "value is still exactly the one you loaded. The TTL is kept.")
    raise TypeError(f"no plan for {type(cmd).__name__}")


def key_of(cmd: WriteCommand) -> bytes:
    return cmd.key


def digest(value: bytes) -> str:
    """Short SHA-256 of a value, for the audit line (never the value itself)."""
    return hashlib.sha256(value).hexdigest()[:16]
