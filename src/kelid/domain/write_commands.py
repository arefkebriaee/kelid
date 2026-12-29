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


def _marker(*parts: bytes) -> bytes:
    """A temporary list marker no real element equals: derived from the command, used and removed in one script."""
    h = hashlib.sha1()
    for p in parts:
        h.update(len(p).to_bytes(4, "big") + p)
    return b"\x00kelid-marker\x00" + h.hexdigest().encode()


def _list_ints(index: int, total: int) -> None:
    if not (isinstance(index, int) and isinstance(total, int)) or index < 0 or total <= index:
        raise ValueError("index must be inside the list length that was loaded")


@dataclass(frozen=True)
class ListSet:
    """Replace the element at ``index`` only if the list still has ``total`` elements and that one is unchanged (FR-LST-003, -005)."""
    key: bytes
    index: int
    total: int
    loaded: bytes
    value: bytes
    mode = "list-set"

    def __post_init__(self):
        _bytes_all(self.key, self.loaded, self.value)
        _list_ints(self.index, self.total)

    @property
    def field(self) -> bytes:
        return str(self.index).encode()


@dataclass(frozen=True)
class ListRemove:
    """Remove exactly the element at ``index`` (never another element with an equal value; FR-LST-004)."""
    key: bytes
    index: int
    total: int
    loaded: bytes
    mode = "list-rem"
    value = b""

    def __post_init__(self):
        _bytes_all(self.key, self.loaded)
        _list_ints(self.index, self.total)

    @property
    def field(self) -> bytes:
        return str(self.index).encode()

    @property
    def marker(self) -> bytes:
        return _marker(self.key, self.field, self.loaded)


@dataclass(frozen=True)
class ListInsert:
    """Insert ``value`` before or after the element at ``index`` (FR-LST-002), same guards as ListSet."""
    key: bytes
    index: int
    total: int
    loaded: bytes
    value: bytes
    where: str                      # before | after
    mode = "list-ins"

    def __post_init__(self):
        _bytes_all(self.key, self.loaded, self.value)
        _list_ints(self.index, self.total)
        if self.where not in ("before", "after"):
            raise ValueError("where must be before or after")

    @property
    def field(self) -> bytes:
        return str(self.index).encode()

    @property
    def marker(self) -> bytes:
        return _marker(self.key, self.field, self.loaded, self.value, self.where.encode())


@dataclass(frozen=True)
class ListPush:
    """Add at the head or the tail. ``total`` is the length the user saw (used to check an unknown outcome)."""
    key: bytes
    side: str                       # head | tail
    value: bytes
    total: int | None = None
    mode = "list-push"

    def __post_init__(self):
        _bytes_all(self.key, self.value)
        if self.side not in ("head", "tail"):
            raise ValueError("side must be head or tail")


@dataclass(frozen=True)
class CreateList:
    key: bytes
    items: tuple[bytes, ...]
    ttl_ms: int | None = None
    mode = "create-list"

    def __post_init__(self):
        if not self.items or len(self.items) > MAX_CREATE_FIELDS:
            raise ValueError(f"a list needs 1 to {MAX_CREATE_FIELDS} elements")
        _bytes_all(self.key, *self.items)
        if self.ttl_ms is not None and self.ttl_ms <= 0:
            raise ValueError("ttl_ms must be positive")

    @property
    def value(self) -> bytes:
        return b"".join(len(m).to_bytes(4, "big") + m for m in self.items)


@dataclass(frozen=True)
class KeyDelete:
    """UNLINK a key, only if it is still the type the user saw (FR-KEY-016)."""
    key: bytes
    typ: str
    mode = "key-delete"
    value = b""

    def __post_init__(self):
        _bytes_all(self.key)


@dataclass(frozen=True)
class KeyRename:
    """RENAME. ``nx`` refuses a taken name (nothing is written); ``overwrite`` replaces it. The TTL travels (FR-KEY-015)."""
    key: bytes
    new_key: bytes
    typ: str
    how: str = "nx"
    mode = "key-rename"

    def __post_init__(self):
        _bytes_all(self.key, self.new_key)
        if self.how not in ("nx", "overwrite"):
            raise ValueError("how must be nx or overwrite")
        if self.key == self.new_key or not self.new_key:
            raise ValueError("the new name must be different and not empty")

    @property
    def field(self) -> bytes:
        return self.new_key

    @property
    def value(self) -> bytes:
        return self.new_key


@dataclass(frozen=True)
class KeyTtl:
    """Set or remove a key's expiry (FR-KEY-017). how: persist | in (ms from now) | at (unix ms)."""
    key: bytes
    typ: str
    how: str
    ms: int = 0
    mode = "key-ttl"

    def __post_init__(self):
        _bytes_all(self.key)
        if self.how not in ("persist", "in", "at"):
            raise ValueError("how must be persist, in or at")
        if self.how != "persist" and self.ms <= 0:
            raise ValueError("ms must be positive")

    @property
    def value(self) -> bytes:
        return f"{self.how}:{self.ms}".encode()


@dataclass(frozen=True)
class KeyCopy:
    """Copy a key to a new name (FR-KEY-018). ``nx`` refuses a taken name; ``overwrite`` replaces it. ``keep_ttl`` false
    gives the copy no expiry."""
    key: bytes
    new_key: bytes
    typ: str
    how: str = "nx"
    keep_ttl: bool = True
    mode = "key-copy"

    def __post_init__(self):
        _bytes_all(self.key, self.new_key)
        if self.how not in ("nx", "overwrite"):
            raise ValueError("how must be nx or overwrite")
        if self.key == self.new_key or not self.new_key:
            raise ValueError("the new name must be different and not empty")

    @property
    def field(self) -> bytes:
        return self.new_key

    @property
    def value(self) -> bytes:
        return self.new_key


MAX_BULK_BATCH = 500              # keys per script call


@dataclass(frozen=True)
class BulkDelete:
    """UNLINK one batch of keys, each only if it is still the type that was listed (FR-KEY-019, -020)."""
    keys: tuple[bytes, ...]
    types: tuple[str, ...]
    mode = "bulk-delete"

    def __post_init__(self):
        if not self.keys or len(self.keys) > MAX_BULK_BATCH or len(self.keys) != len(self.types):
            raise ValueError(f"a batch has 1 to {MAX_BULK_BATCH} keys, each with its type")
        _bytes_all(*self.keys)

    @property
    def key(self) -> bytes:                       # the first key stands for the batch in the audit and the log
        return self.keys[0]

    @property
    def field(self) -> bytes:
        return f"{len(self.keys)} keys".encode()

    @property
    def value(self) -> bytes:
        return b"".join(len(k).to_bytes(4, "big") + k for k in self.keys)


MAX_STREAM_FIELDS = 1000
MAX_ACK = 500                     # one page of pending entries


@dataclass(frozen=True)
class Trim:
    """Trimming done by the same XADD. ``approx`` may keep more than asked (the server frees whole nodes)."""
    kind: str                       # MAXLEN | MINID
    threshold: bytes
    approx: bool = False

    def __post_init__(self):
        _bytes_all(self.threshold)
        if self.kind not in ("MAXLEN", "MINID"):
            raise ValueError("trim is MAXLEN or MINID")
        if self.kind == "MAXLEN" and (not self.threshold.isdigit() or int(self.threshold) == 0):
            raise ValueError("MAXLEN is a whole number above 0")
        if self.kind == "MINID" and stream_id_problem(self.threshold, auto=False):
            raise ValueError("MINID is an entry ID, for example 1712000000000-0")


def stream_id_problem(raw: bytes, auto: bool = True) -> str:
    """'' when ``raw`` is an ID the server can take: ms, ms-seq, and with ``auto`` also * and ms-*."""
    if auto and raw == b"*":
        return ""
    ms, dash, seq = raw.partition(b"-")
    ok = ms.isdigit() and int(ms) < 2 ** 64 and (not dash or (seq.isdigit() and int(seq) < 2 ** 64) or (auto and seq == b"*"))
    return "" if ok else "An ID is milliseconds-sequence, for example 1712000000000-0."


@dataclass(frozen=True)
class StreamAdd:
    """Append one entry (FR-STM-003). A stream that is gone is never created again (NOMKSTREAM). Field order and
    repeated names are kept. ``after`` is the last ID seen before sending, to look for the entry after a lost reply."""
    key: bytes
    fields: tuple[tuple[bytes, bytes], ...]
    entry_id: bytes = b"*"
    trim: Trim | None = None
    after: bytes = b"0"
    mode = "stream-add"

    def __post_init__(self):
        if not self.fields or len(self.fields) > MAX_STREAM_FIELDS:
            raise ValueError(f"an entry needs 1 to {MAX_STREAM_FIELDS} fields")
        _bytes_all(self.key, self.entry_id, self.after, *(x for p in self.fields for x in p))
        if stream_id_problem(self.entry_id):
            raise ValueError(stream_id_problem(self.entry_id))

    @property
    def value(self) -> bytes:
        return b"".join(len(x).to_bytes(4, "big") + x for p in self.fields for x in p)


@dataclass(frozen=True)
class StreamDelete:
    """Delete one entry (FR-STM-004). Entries never change, so there is nothing to compare first."""
    key: bytes
    entry_id: bytes
    mode = "stream-del"
    value = b""

    def __post_init__(self):
        _bytes_all(self.key, self.entry_id)
        if stream_id_problem(self.entry_id, auto=False):
            raise ValueError(stream_id_problem(self.entry_id, auto=False))

    @property
    def field(self) -> bytes:
        return self.entry_id


@dataclass(frozen=True)
class StreamAck:
    """Acknowledge entries of one group (FR-STM-009), each only if it still has the owner and delivery count that
    were listed. ``rows``: (entry ID, consumer, deliveries)."""
    key: bytes
    group: bytes
    rows: tuple[tuple[bytes, bytes, int], ...]
    mode = "stream-ack"

    def __post_init__(self):
        if not self.rows or len(self.rows) > MAX_ACK:
            raise ValueError(f"acknowledge 1 to {MAX_ACK} entries at a time")
        _bytes_all(self.key, self.group, *(x for i, c, _ in self.rows for x in (i, c)))

    @property
    def field(self) -> bytes:
        return self.group

    @property
    def value(self) -> bytes:
        return b" ".join(i for i, _, _ in self.rows)


@dataclass(frozen=True)
class Publish:
    """PUBLISH (FR-PUB-003). An empty message is allowed."""
    channel: bytes
    payload: bytes
    mode = "publish"

    def __post_init__(self):
        _bytes_all(self.channel, self.payload)
        if not self.channel:
            raise ValueError("a channel name is needed")

    @property
    def key(self) -> bytes:                       # what the audit line names
        return self.channel

    @property
    def value(self) -> bytes:
        return self.payload


WriteCommand = (SetString | SaveString | HashSetField | HashDelField | CreateHash | SetAdd | SetRemove | ZsetAdd
                | ZsetSetScore | ZsetRemove | CreateSet | CreateZset | ListSet | ListRemove | ListInsert | ListPush
                | CreateList | KeyDelete | KeyRename | KeyTtl | KeyCopy | BulkDelete
                | StreamAdd | StreamDelete | StreamAck | Publish)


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
    if isinstance(cmd, StreamAdd):
        step = [b"XADD", cmd.key, b"NOMKSTREAM"]
        t = cmd.trim
        if t is not None:
            step += [t.kind.encode(), b"~" if t.approx else b"=", t.threshold]
        step += [cmd.entry_id, *(x for p in cmd.fields for x in p)]
        note = "Adds one entry. It is not created again if the stream is gone."
        if t is not None:
            what = f"to about {t.threshold.decode()} entries" if t.kind == "MAXLEN" else f"of entries older than {t.threshold.decode()}"
            note = (f"Adds one entry and trims the stream {what}"
                    + (" (approximate: may keep more)" if t.approx else "") + ". Trimmed entries cannot be restored.")
        return WritePlan((tuple(step),), "Add stream entry and trim" if t else "Add stream entry", t is not None, note)
    if isinstance(cmd, StreamDelete):
        return WritePlan(((b"XDEL", cmd.key, cmd.entry_id),), "Delete stream entry", True,
                         "Removes the entry; this cannot be undone. A group that has it pending keeps the pending reference.")
    if isinstance(cmd, Publish):
        return WritePlan(((b"PUBLISH", cmd.channel, cmd.payload),), "Publish message", False,
                         "Subscribers receive it at once. It is not stored and cannot be recalled.")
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
    def sha(b: bytes) -> bytes:
        return hashlib.sha1(b).hexdigest().encode()

    if isinstance(cmd, StreamAck):
        flat = [x for i, c, n in cmd.rows for x in (i, c, str(n).encode())]
        return WritePlan((evalsha(sc.STREAM_ACK, cmd.group, *flat),), "Acknowledge pending entries", True,
                         "Runs the pinned script: XACK for each entry, only if it still has the consumer and delivery count "
                         "you saw. Acknowledged entries leave the pending list and are not redelivered.")

    if isinstance(cmd, ListSet):
        guard = (str(cmd.index).encode(), str(cmd.total).encode(), sha(cmd.loaded))
        return WritePlan((evalsha(sc.LIST_SET, *guard, cmd.value),), "Change list element", False,
                         f"Runs the pinned script: LSET key {cmd.index} <value>, only if the list still has "
                         f"{cmd.total} elements and element {cmd.index} is exactly the one you loaded.")
    if isinstance(cmd, ListRemove):
        guard = (str(cmd.index).encode(), str(cmd.total).encode(), sha(cmd.loaded))
        return WritePlan((evalsha(sc.LIST_REMOVE, *guard, cmd.marker),), "Remove list element", True,
                         f"Runs the pinned script: removes exactly element {cmd.index} (through a temporary marker, "
                         f"so equal values elsewhere stay), only if the list still has {cmd.total} elements and that "
                         "element is the one you loaded. Removing the last element removes the key.")
    if isinstance(cmd, ListInsert):
        guard = (str(cmd.index).encode(), str(cmd.total).encode(), sha(cmd.loaded))
        return WritePlan((evalsha(sc.LIST_INSERT, *guard, cmd.where.encode(), cmd.marker, cmd.value),),
                         "Insert list element", False,
                         f"Runs the pinned script: inserts the value {cmd.where} element {cmd.index}, only if the list "
                         f"still has {cmd.total} elements and that element is the one you loaded.")
    if isinstance(cmd, ListPush):
        return WritePlan((evalsha(sc.LIST_PUSH, cmd.side.encode(), cmd.value),), "Add list element", False,
                         f"Runs the pinned script: {'LPUSH' if cmd.side == 'head' else 'RPUSH'} key <value>, only if the "
                         "key still exists as a list.")
    if isinstance(cmd, CreateList):
        return WritePlan((evalsha(sc.CREATE_LIST, ttl_arg, *cmd.items),), "Create list key", False,
                         f"Runs the pinned script: RPUSH key with {len(cmd.items)} element(s){ttl}, only if the key "
                         "does not exist.")
    if isinstance(cmd, KeyDelete):
        return WritePlan((evalsha(sc.KEY_UNLINK, cmd.typ.encode()),), "Delete key", True,
                         f"Runs the pinned script: UNLINK key, only if it is still a {cmd.typ}. The key and all of "
                         "its data are removed; this cannot be undone.")
    if isinstance(cmd, KeyRename):
        step = (b"EVALSHA", sc.sha1(sc.KEY_RENAME).encode(), b"2", cmd.key, cmd.new_key, cmd.typ.encode(), cmd.how.encode())
        return WritePlan((step,), "Rename key" if cmd.how == "nx" else "Rename key and overwrite the target",
                         cmd.how == "overwrite",
                         "Runs the pinned script: " + ("RENAME key newkey, only if newkey does not exist"
                                                       if cmd.how == "nx" else "RENAME key newkey; an existing newkey is replaced")
                         + f", and only if the key is still a {cmd.typ}. The TTL moves with the key.")
    if isinstance(cmd, KeyCopy):
        step = (b"EVALSHA", sc.sha1(sc.KEY_COPY).encode(), b"2", cmd.key, cmd.new_key, cmd.typ.encode(), cmd.how.encode(),
                b"keep" if cmd.keep_ttl else b"drop")
        return WritePlan((step,), "Duplicate key" if cmd.how == "nx" else "Duplicate key and overwrite the target",
                         cmd.how == "overwrite",
                         "Runs the pinned script: COPY key newkey (DUMP and RESTORE on a server without COPY), "
                         + ("only if newkey does not exist" if cmd.how == "nx" else "an existing newkey is replaced")
                         + f", and only if the key is still a {cmd.typ}. "
                         + ("The copy keeps the TTL." if cmd.keep_ttl else "The copy has no TTL."))
    if isinstance(cmd, BulkDelete):
        step = (b"EVALSHA", sc.sha1(sc.KEYS_UNLINK).encode(), str(len(cmd.keys)).encode(), *cmd.keys,
                *(t.encode() for t in cmd.types))
        return WritePlan((step,), f"Delete {len(cmd.keys)} keys", True,
                         f"Runs the pinned script: UNLINK for each of {len(cmd.keys)} keys, each only if it is still "
                         "the type that was listed. Keys already gone are counted, not an error.")
    if isinstance(cmd, KeyTtl):
        how = {"persist": "PERSIST key", "in": f"PEXPIRE key {cmd.ms}", "at": f"PEXPIREAT key {cmd.ms}"}[cmd.how]
        return WritePlan((evalsha(sc.KEY_TTL, cmd.typ.encode(), cmd.how.encode(), str(cmd.ms).encode()),),
                         "Remove expiry" if cmd.how == "persist" else "Set expiry", False,
                         f"Runs the pinned script: {how}, only if the key is still a {cmd.typ}.")
    raise TypeError(f"no plan for {type(cmd).__name__}")


def key_of(cmd: WriteCommand) -> bytes:
    return cmd.key


def digest(value: bytes) -> str:
    """Short SHA-256 of a value, for the audit line (never the value itself)."""
    return hashlib.sha256(value).hexdigest()[:16]
