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


MAX_CREATE_FIELDS = 1000          # one script call: well under Lua's argument limit


@dataclass(frozen=True)
class HashSetField:
    """Add a field (loaded None: it must not exist) or change one (it must still equal ``loaded``). Other fields
    and the key's TTL are untouched (FR-HSH-002, -005)."""
    key: bytes
    field: bytes
    loaded: bytes | None
    value: bytes
    mode = "hash-set"

    def __post_init__(self):
        if not all(isinstance(x, bytes) for x in (self.key, self.field, self.value)) or \
                not (self.loaded is None or isinstance(self.loaded, bytes)):
            raise TypeError("key, field, loaded and value must be bytes")


@dataclass(frozen=True)
class HashDelField:
    """Delete one field, only if it still equals ``loaded`` (FR-HSH-003). Removing the last field removes the key."""
    key: bytes
    field: bytes
    loaded: bytes
    mode = "hash-del"
    value = b""

    def __post_init__(self):
        if not all(isinstance(x, bytes) for x in (self.key, self.field, self.loaded)):
            raise TypeError("key, field and loaded must be bytes")


@dataclass(frozen=True)
class CreateHash:
    """Create a hash with its first fields in one step; refuses if the key exists (FR-KEY-024)."""
    key: bytes
    fields: tuple[tuple[bytes, bytes], ...]
    ttl_ms: int | None = None
    mode = "create-hash"

    def __post_init__(self):
        if not isinstance(self.key, bytes) or not self.fields or len(self.fields) > MAX_CREATE_FIELDS:
            raise ValueError(f"a hash needs 1 to {MAX_CREATE_FIELDS} fields")
        if len({f for f, _ in self.fields}) != len(self.fields):
            raise ValueError("duplicate field names")
        if not all(isinstance(f, bytes) and isinstance(v, bytes) for f, v in self.fields):
            raise TypeError("fields and values must be bytes")
        if self.ttl_ms is not None and self.ttl_ms <= 0:
            raise ValueError("ttl_ms must be positive")

    @property
    def value(self) -> bytes:                       # what the audit digests: all fields, length-prefixed
        return b"".join(len(x).to_bytes(4, "big") + x for f, v in self.fields for x in (f, v))


def score_problem(raw: bytes) -> str:
    """'' when ``raw`` is a score the server accepts (a number, inf or -inf; not NaN), else why not."""
    try:
        n = float(raw.decode("ascii").strip())
    except (UnicodeDecodeError, ValueError):
        return "A score must be a number (for example 1.5, -3, inf)."
    return "A score cannot be NaN." if n != n else ""


def _bytes_all(*xs: object) -> None:
    if not all(isinstance(x, bytes) for x in xs):
        raise TypeError("key, members, scores and values must be bytes")


@dataclass(frozen=True)
class SetAdd:
    """Add one member to a set; if it is already there nothing is written (FR-SET-002)."""
    key: bytes
    value: bytes                    # the member
    mode = "set-add"

    def __post_init__(self):
        _bytes_all(self.key, self.value)


@dataclass(frozen=True)
class SetRemove:
    """Remove one member (FR-SET-003). Removing the last member removes the key."""
    key: bytes
    field: bytes                    # the member
    mode = "set-rem"
    value = b""

    def __post_init__(self):
        _bytes_all(self.key, self.field)


@dataclass(frozen=True)
class ZsetAdd:
    """Add a member with a score; a member that exists is a conflict, not an overwrite (FR-ZST-002)."""
    key: bytes
    field: bytes                    # the member
    value: bytes                    # the score, as text
    mode = "zset-add"

    def __post_init__(self):
        _bytes_all(self.key, self.field, self.value)
        if score_problem(self.value):
            raise ValueError(score_problem(self.value))


@dataclass(frozen=True)
class ZsetSetScore:
    """Change a member's score, only if it still has the score the user loaded (FR-ZST-003). TTL untouched."""
    key: bytes
    field: bytes
    loaded: bytes                   # the score as loaded
    value: bytes                    # the new score
    mode = "zset-set"

    def __post_init__(self):
        _bytes_all(self.key, self.field, self.loaded, self.value)
        if score_problem(self.value):
            raise ValueError(score_problem(self.value))


@dataclass(frozen=True)
class ZsetRemove:
    """Remove a member, only if it still has the loaded score (FR-ZST-004)."""
    key: bytes
    field: bytes
    loaded: bytes
    mode = "zset-rem"
    value = b""

    def __post_init__(self):
        _bytes_all(self.key, self.field, self.loaded)


@dataclass(frozen=True)
class CreateSet:
    key: bytes
    members: tuple[bytes, ...]
    ttl_ms: int | None = None
    mode = "create-set"

    def __post_init__(self):
        if not self.members or len(self.members) > MAX_CREATE_FIELDS or len(set(self.members)) != len(self.members):
            raise ValueError(f"a set needs 1 to {MAX_CREATE_FIELDS} distinct members")
        _bytes_all(self.key, *self.members)
        if self.ttl_ms is not None and self.ttl_ms <= 0:
            raise ValueError("ttl_ms must be positive")

    @property
    def value(self) -> bytes:
        return b"".join(len(m).to_bytes(4, "big") + m for m in self.members)


@dataclass(frozen=True)
class CreateZset:
    key: bytes
    pairs: tuple[tuple[bytes, bytes], ...]          # (member, score text)
    ttl_ms: int | None = None
    mode = "create-zset"

    def __post_init__(self):
        if not self.pairs or len(self.pairs) > MAX_CREATE_FIELDS or len({m for m, _ in self.pairs}) != len(self.pairs):
            raise ValueError(f"a sorted set needs 1 to {MAX_CREATE_FIELDS} distinct members")
        _bytes_all(self.key, *(x for p in self.pairs for x in p))
        for _, sc in self.pairs:
            if score_problem(sc):
                raise ValueError(score_problem(sc))
        if self.ttl_ms is not None and self.ttl_ms <= 0:
            raise ValueError("ttl_ms must be positive")

    @property
    def value(self) -> bytes:
        return b"".join(len(x).to_bytes(4, "big") + x for m, sc in self.pairs for x in (m, sc))


WriteCommand = (SetString | SaveString | HashSetField | HashDelField | CreateHash | SetAdd | SetRemove | ZsetAdd
                | ZsetSetScore | ZsetRemove | CreateSet | CreateZset)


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
    from kelid.domain import scripts as sc

    def evalsha(body: bytes, *args: bytes) -> tuple:
        return (b"EVALSHA", sc.sha1(body).encode(), b"1", cmd.key, *args)

    if isinstance(cmd, HashSetField):
        add = cmd.loaded is None
        step = evalsha(sc.HASH_SET_FIELD, b"add" if add else b"edit", cmd.field,
                       b"" if add else hashlib.sha1(cmd.loaded).hexdigest().encode(), cmd.value)
        return WritePlan((step,), "Add hash field" if add else "Change hash field", False,
                         "Runs the pinned script: HSET key field <value>, only if the field " +
                         ("does not exist yet." if add else "still has exactly the value you loaded.") +
                         " Other fields and the TTL are not touched.")
    if isinstance(cmd, HashDelField):
        step = evalsha(sc.HASH_DEL_FIELD, cmd.field, hashlib.sha1(cmd.loaded).hexdigest().encode())
        return WritePlan((step,), "Delete hash field", True,
                         "Runs the pinned script: HDEL key field, only if the field still has exactly the value you "
                         "loaded. Deleting the last field removes the key.")
    if isinstance(cmd, CreateHash):
        flat = [x for f, v in cmd.fields for x in (f, v)]
        step = evalsha(sc.CREATE_HASH, str(cmd.ttl_ms).encode() if cmd.ttl_ms else b"", *flat)
        return WritePlan((step,), "Create hash key", False,
                         f"Runs the pinned script: HSET key with {len(cmd.fields)} field(s)"
                         + (f" and PEXPIRE {cmd.ttl_ms}" if cmd.ttl_ms else "") + ", only if the key does not exist.")
    ttl = f" and PEXPIRE {cmd.ttl_ms}" if getattr(cmd, "ttl_ms", None) else ""
    ttl_arg = str(cmd.ttl_ms).encode() if getattr(cmd, "ttl_ms", None) else b""
    if isinstance(cmd, SetAdd):
        return WritePlan((evalsha(sc.SET_ADD, cmd.value),), "Add set member", False,
                         "Runs the pinned script: SADD key member. If the member is already in the set nothing changes.")
    if isinstance(cmd, SetRemove):
        return WritePlan((evalsha(sc.SET_REM, cmd.field),), "Remove set member", True,
                         "Runs the pinned script: SREM key member. Removing the last member removes the key.")
    if isinstance(cmd, ZsetAdd):
        return WritePlan((evalsha(sc.ZSET_ADD, cmd.field, cmd.value),), "Add sorted-set member", False,
                         "Runs the pinned script: ZADD key score member, only if the member is not in the set yet.")
    if isinstance(cmd, ZsetSetScore):
        return WritePlan((evalsha(sc.ZSET_SET_SCORE, cmd.field, cmd.loaded, cmd.value),), "Change member score", False,
                         "Runs the pinned script: ZADD key score member, only if the member still has exactly the "
                         "score you loaded. The TTL is not touched.")
    if isinstance(cmd, ZsetRemove):
        return WritePlan((evalsha(sc.ZSET_REM, cmd.field, cmd.loaded),), "Remove sorted-set member", True,
                         "Runs the pinned script: ZREM key member, only if the member still has the score you loaded. "
                         "Removing the last member removes the key.")
    if isinstance(cmd, CreateSet):
        return WritePlan((evalsha(sc.CREATE_SET, ttl_arg, *cmd.members),), "Create set key", False,
                         f"Runs the pinned script: SADD key with {len(cmd.members)} member(s){ttl}, only if the key "
                         "does not exist.")
    if isinstance(cmd, CreateZset):
        flat = [x for m, score in cmd.pairs for x in (score, m)]
        return WritePlan((evalsha(sc.CREATE_ZSET, ttl_arg, *flat),), "Create sorted-set key", False,
                         f"Runs the pinned script: ZADD key with {len(cmd.pairs)} member(s){ttl}, only if the key "
                         "does not exist.")
    raise TypeError(f"no plan for {type(cmd).__name__}")


def key_of(cmd: WriteCommand) -> bytes:
    return cmd.key


def digest(value: bytes) -> str:
    """Short SHA-256 of a value, for the audit line (never the value itself)."""
    return hashlib.sha256(value).hexdigest()[:16]
