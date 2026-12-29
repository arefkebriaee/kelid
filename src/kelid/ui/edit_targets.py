"""What an edit dialog is editing (string value, hash field, new key). Qt-free; builds the typed write command.

The dialog presenter is generic: a target says which command a save is, how to retry it after a conflict, and
what to offer when the key is gone or already there.
"""
from __future__ import annotations

from dataclasses import dataclass

from kelid.domain.decoders import escape_name
from kelid.domain.write_commands import (CreateHash, CreateList, CreateSet, CreateZset, HashSetField, ListInsert, ListPush,
                                         ListSet, SaveString, SetAdd, SetString,
                                         WriteCommand, ZsetAdd, ZsetSetScore, score_problem)


@dataclass(frozen=True)
class EditRequest:
    kind: str                       # string | hash_field | hash_add | hash_delete | set_add | set_delete | zset_add | zset_score | zset_delete | list_add | list_edit | list_delete | stream_add | stream_delete | stream_ack | create
    key: bytes | None = None
    field: bytes | None = None
    loaded: bytes | None = None
    total: int | None = None        # member / element count as loaded (list edits pin it; *_delete warns on the last one)
    rows: tuple = ()                # stream_ack: (entry ID, consumer, deliveries); field is the group


class StringTarget:
    title, create, needs_key, needs_field, types = "Edit string value", False, False, False, ()
    done_kind = "saved"

    def __init__(self, key: bytes, loaded: bytes):
        self.key, self.loaded = key, loaded
        self.label = escape_name(key)

    def command(self, name, value, ttl_ms) -> WriteCommand:
        return SaveString(self.key, self.loaded, value)

    def rebase(self, cmd, current: bytes) -> WriteCommand:
        return SaveString(cmd.key, current, cmd.value)

    def recreate(self, cmd) -> WriteCommand | None:
        return SetString(cmd.key, cmd.value, "create", None)

    def overwrite(self, cmd) -> WriteCommand | None:
        return None


class HashFieldTarget:
    create, needs_key, needs_field, types = False, False, False, ()
    done_kind = "saved"

    def __init__(self, key: bytes, field: bytes, loaded: bytes):
        self.key, self.field, self.loaded = key, field, loaded
        self.title = "Edit hash field"
        self.label = f"{escape_name(key)}  ·  {escape_name(field)}"

    def command(self, name, value, ttl_ms) -> WriteCommand:
        return HashSetField(self.key, self.field, self.loaded, value)

    def rebase(self, cmd, current: bytes) -> WriteCommand:
        return HashSetField(cmd.key, cmd.field, current, cmd.value)

    def recreate(self, cmd) -> WriteCommand | None:
        return None                                   # a hash is not silently re-created from one field

    def overwrite(self, cmd) -> WriteCommand | None:
        return None


class HashAddTarget:
    create, needs_key, needs_field, types, loaded = False, False, True, (), None
    done_kind = "saved"
    title = "Add hash field"

    def __init__(self, key: bytes):
        self.key = key
        self.label = escape_name(key)

    def command(self, name, value, ttl_ms) -> WriteCommand:
        return HashSetField(self.key, name, None, value)

    def rebase(self, cmd, current: bytes) -> WriteCommand:
        return HashSetField(cmd.key, cmd.field, current, cmd.value)   # the field exists now: this is an edit of it

    def recreate(self, cmd) -> WriteCommand | None:
        return None

    def overwrite(self, cmd) -> WriteCommand | None:
        return None


class SetAddTarget:
    create, needs_key, needs_field, types, loaded = False, False, False, (), None
    done_kind = "saved"
    title = "Add set member"

    def __init__(self, key: bytes):
        self.key = key
        self.label = escape_name(key)

    def command(self, name, value, ttl_ms) -> WriteCommand:
        return SetAdd(self.key, value)

    def rebase(self, cmd, current: bytes) -> WriteCommand:
        return cmd

    def recreate(self, cmd) -> WriteCommand | None:
        return None

    def overwrite(self, cmd) -> WriteCommand | None:
        return None


class ZsetAddTarget:
    create, needs_key, needs_field, types, loaded = False, False, True, (), None
    done_kind = "saved"
    title = "Add sorted-set member"

    def __init__(self, key: bytes):
        self.key = key
        self.label = escape_name(key)

    def check(self, value: bytes) -> str:
        return score_problem(value)

    def command(self, name, value, ttl_ms) -> WriteCommand:
        return ZsetAdd(self.key, name, value)

    def rebase(self, cmd, current: bytes) -> WriteCommand:
        return ZsetSetScore(cmd.key, cmd.field, current, cmd.value)     # the member exists now: this is a score edit

    def recreate(self, cmd) -> WriteCommand | None:
        return None

    def overwrite(self, cmd) -> WriteCommand | None:
        return None


class ZsetScoreTarget:
    create, needs_key, needs_field, types = False, False, False, ()
    done_kind = "saved"
    title = "Edit member score"

    def __init__(self, key: bytes, member: bytes, loaded: bytes):
        self.key, self.member, self.loaded = key, member, loaded
        self.label = f"{escape_name(key)}  ·  {escape_name(member)}"

    def check(self, value: bytes) -> str:
        return score_problem(value)

    def command(self, name, value, ttl_ms) -> WriteCommand:
        return ZsetSetScore(self.key, self.member, self.loaded, value)

    def rebase(self, cmd, current: bytes) -> WriteCommand:
        return ZsetSetScore(cmd.key, cmd.field, current, cmd.value)

    def recreate(self, cmd) -> WriteCommand | None:
        return None

    def overwrite(self, cmd) -> WriteCommand | None:
        return None


class ListEditTarget:
    create, needs_key, needs_field, types = False, False, False, ()
    done_kind = "saved"
    title = "Edit list element"

    def __init__(self, key: bytes, index: int, loaded: bytes, total: int):
        self.key, self.index, self.loaded, self.total = key, index, loaded, total
        self.label = f"{escape_name(key)}  ·  [{index}]"

    def command(self, name, value, ttl_ms) -> WriteCommand:
        return ListSet(self.key, self.index, self.total, self.loaded, value)

    def rebase(self, cmd, current: bytes) -> WriteCommand:
        return ListSet(cmd.key, cmd.index, cmd.total, current, cmd.value)

    def recreate(self, cmd) -> WriteCommand | None:
        return None

    def overwrite(self, cmd) -> WriteCommand | None:
        return None


class ListAddTarget:
    """Add an element: at the tail or head, or next to the row that was selected. The chooser holds the position."""
    create, needs_key, needs_field = False, False, False
    done_kind = "saved"
    title = "Add list element"

    def __init__(self, key: bytes, index: int | None, loaded: bytes | None, total: int | None):
        self.key, self.index, self.loaded, self.total = key, index, loaded, total
        self.label = escape_name(key)
        self.types = ("tail", "head") + (("before selected", "after selected") if index is not None else ())
        self.type = "tail"
        self.loaded = None                  # the dialog starts empty; the selected element is only the anchor
        self._anchor = loaded

    def command(self, name, value, ttl_ms) -> WriteCommand:
        if self.type in ("tail", "head"):
            return ListPush(self.key, self.type, value, self.total)
        return ListInsert(self.key, self.index, self.total, self._anchor, value,
                          "before" if self.type.startswith("before") else "after")

    def rebase(self, cmd, current: bytes) -> WriteCommand:
        return ListInsert(cmd.key, cmd.index, cmd.total, current, cmd.value, cmd.where)

    def recreate(self, cmd) -> WriteCommand | None:
        return None

    def overwrite(self, cmd) -> WriteCommand | None:
        return None


class CreateTarget:
    """A new key. ``type`` is chosen in the dialog (string or hash)."""
    create, needs_key, loaded = True, True, None
    done_kind = "created"
    title = "New key"
    types = ("string", "hash", "set", "zset", "list")

    def __init__(self, type_: str = "string"):
        self.type = type_
        self.label = ""

    @property
    def needs_field(self) -> bool:
        return self.type in ("hash", "zset")

    def check(self, value: bytes) -> str:
        return score_problem(value) if self.type == "zset" else ""

    def command(self, name, value, ttl_ms) -> WriteCommand:
        raise NotImplementedError                                     # create_command builds it (needs key and field)

    def create_command(self, key: bytes, field: bytes | None, value: bytes, ttl_ms: int | None) -> WriteCommand:
        if self.type == "hash":
            return CreateHash(key, ((field, value),), ttl_ms)
        if self.type == "set":
            return CreateSet(key, (value,), ttl_ms)
        if self.type == "zset":
            return CreateZset(key, ((field, value),), ttl_ms)
        if self.type == "list":
            return CreateList(key, (value,), ttl_ms)
        return SetString(key, value, "create", ttl_ms)

    def rebase(self, cmd, current: bytes) -> WriteCommand:
        return cmd

    def recreate(self, cmd) -> WriteCommand | None:
        return None

    def overwrite(self, cmd) -> WriteCommand | None:
        """Only a string create offers overwrite (a typed, destructive confirmation)."""
        return SetString(cmd.key, cmd.value, "overwrite", cmd.ttl_ms) if isinstance(cmd, SetString) else None


def target_for(req: EditRequest | None):
    if req is None or req.kind == "create":
        return CreateTarget()
    if req.kind == "string":
        return StringTarget(req.key, req.loaded)
    if req.kind == "hash_field":
        return HashFieldTarget(req.key, req.field, req.loaded)
    if req.kind == "hash_add":
        return HashAddTarget(req.key)
    if req.kind == "set_add":
        return SetAddTarget(req.key)
    if req.kind == "zset_add":
        return ZsetAddTarget(req.key)
    if req.kind == "zset_score":
        return ZsetScoreTarget(req.key, req.field, req.loaded)
    if req.kind == "list_edit":
        return ListEditTarget(req.key, int(req.field), req.loaded, req.total)
    if req.kind == "list_add":
        idx = int(req.field) if req.field is not None else None
        return ListAddTarget(req.key, idx, req.loaded, req.total)
    raise ValueError(f"unknown edit kind {req.kind!r}")
