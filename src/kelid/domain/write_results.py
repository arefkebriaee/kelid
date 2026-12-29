"""Results of a write are values, not exceptions (ADR-0019). Pure."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Applied:
    op_id: int


@dataclass(frozen=True)
class Exists:
    """Create refused by the server because the key exists. Nothing was written."""
    op_id: int


@dataclass(frozen=True)
class Rejected:
    """The server refused the command. One command was sent; nothing was changed."""
    op_id: int
    code: str            # OOM | NOPERM | READONLY | WRONGTYPE | OTHER
    message: str


@dataclass(frozen=True)
class NotSent:
    """Certain that no write reached the server (read-only, not connected, or the send itself failed)."""
    op_id: int
    reason: str


@dataclass(frozen=True)
class OutcomeUnknown:
    """The command was sent and the reply was lost. Never resent; ``Session.verify(op_id)`` reads the key."""
    op_id: int
    epoch: int
    message: str


@dataclass(frozen=True)
class Conflict:
    """The stored value is not the one that was loaded. Nothing was written."""
    op_id: int
    current: bytes


@dataclass(frozen=True)
class Missing:
    """The key expired or was deleted. Nothing was written."""
    op_id: int


@dataclass(frozen=True)
class WrongType:
    """The key is not a string any more. Nothing was written."""
    op_id: int
    actual: str


@dataclass(frozen=True)
class FieldMissing:
    """The hash field was removed by someone else. Nothing was written."""
    op_id: int


@dataclass(frozen=True)
class Deleted:
    """A field was deleted; ``left`` fields remain (0: the key no longer exists)."""
    op_id: int
    left: int


@dataclass(frozen=True)
class Present:
    """A set member to add is already there. Nothing was written."""
    op_id: int


@dataclass(frozen=True)
class ListChanged:
    """The list length is not the one that was loaded, so indexes may have shifted. Nothing was written."""
    op_id: int
    length: int


@dataclass(frozen=True)
class BulkDone:
    """One batch of a bulk delete ran: ``deleted`` removed, ``gone`` already missing, ``changed`` left alone (type changed)."""
    op_id: int
    deleted: int
    gone: int
    changed: int


@dataclass(frozen=True)
class EntryAdded:
    """XADD stored the entry under ``entry_id``."""
    op_id: int
    entry_id: bytes


@dataclass(frozen=True)
class EntryDeleted:
    """XDEL ran; ``count`` 0 means the entry was already gone."""
    op_id: int
    count: int


@dataclass(frozen=True)
class AckDone:
    """``acked`` of ``asked`` entries were acknowledged; the others had changed hands or were no longer pending."""
    op_id: int
    acked: int
    asked: int


@dataclass(frozen=True)
class GroupMissing:
    """The consumer group no longer exists. Nothing was written."""
    op_id: int


@dataclass(frozen=True)
class Published:
    """PUBLISH was accepted; ``receivers`` subscribers of this node got it."""
    op_id: int
    receivers: int


WriteResult = (Applied | Exists | Rejected | NotSent | OutcomeUnknown | Conflict | Missing | WrongType
               | FieldMissing | Deleted | Present | ListChanged | BulkDone
               | EntryAdded | EntryDeleted | AckDone | GroupMissing | Published)

ERROR_CODES = ("OOM", "NOPERM", "READONLY", "WRONGTYPE")


# redis-py strips the prefix from the messages of these, so the code comes from the exception class
_CODE_OF_CLASS = {"OutOfMemoryError": "OOM", "NoPermissionError": "NOPERM", "ReadOnlyError": "READONLY"}


def error_code(message: str, kind: str = "") -> str:
    """The code of a refusal; ``kind`` is the exception's class name."""
    if kind in _CODE_OF_CLASS:
        return _CODE_OF_CLASS[kind]
    head = message.strip().split(" ", 1)[0].upper()
    return head if head in ERROR_CODES else "OTHER"
