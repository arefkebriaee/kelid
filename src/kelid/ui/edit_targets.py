"""What an edit dialog is editing (string value, hash field, new key). Qt-free; builds the typed write command.

The dialog presenter is generic: a target says which command a save is, how to retry it after a conflict, and
what to offer when the key is gone or already there.
"""
from __future__ import annotations

from dataclasses import dataclass

from kelid.domain.decoders import escape_name
from kelid.domain.write_commands import (CreateHash, HashSetField, SaveString, SetString, WriteCommand)


@dataclass(frozen=True)
class EditRequest:
    kind: str                       # string | hash_field | hash_add | hash_delete | create
    key: bytes | None = None
    field: bytes | None = None
    loaded: bytes | None = None
    total: int | None = None        # hash_delete: HLEN as loaded, to warn when the last field goes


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


class CreateTarget:
    """A new key. ``type`` is chosen in the dialog (string or hash)."""
    create, needs_key, loaded = True, True, None
    done_kind = "created"
    title = "New key"
    types = ("string", "hash")

    def __init__(self, type_: str = "string"):
        self.type = type_
        self.label = ""

    @property
    def needs_field(self) -> bool:
        return self.type == "hash"

    def command(self, name, value, ttl_ms) -> WriteCommand:
        raise NotImplementedError                                     # built by the presenter (needs key and field)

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
    raise ValueError(f"unknown edit kind {req.kind!r}")
