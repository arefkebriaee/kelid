"""Delete, rename and set the TTL of the open key (FR-KEY-015 to -017, SAFE-005, -006). Not a window: it asks the
prompt and confirm hosts, writes, then tells the browser. Qt-free; the dialogs it uses have their own views."""
from __future__ import annotations

import time
from typing import Callable

from kelid.domain import write_results as wr
from kelid.domain.decoders import escape_name
from kelid.domain.edit_codec import EscapeError, from_escaped
from kelid.domain.key_ops import HINT, TtlChoice, parse_ttl
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import KeyCopy, KeyDelete, KeyRename, KeyTtl, plan
from kelid.ui.confirm_dialog_presenter import ConfirmHost, ConfirmSpec
from kelid.ui.prompt_dialog_presenter import PromptHost, PromptSpec


class KeyOpsFlow:
    def __init__(self, session, watch, profile: ConnectionProfile, confirm: ConfirmHost, prompt: PromptHost,
                 notify: Callable[[str], None], on_done: Callable[[str, bytes], None],
                 clock: Callable[[], float] = time.time):
        self._session, self._watch, self._profile = session, watch, profile
        self._confirm, self._prompt, self._notify, self._on_done, self._clock = confirm, prompt, notify, on_done, clock

    def _where(self) -> str:
        return f"{self._profile.name} ({self._profile.env})"

    def _typed(self) -> str | None:
        return self._profile.name if self._profile.env == "prod" else None

    # ---- delete -------------------------------------------------------------------------------------
    def delete(self, key: bytes, typ: str) -> None:
        cmd = KeyDelete(key, typ)
        p = plan(cmd)
        spec = ConfirmSpec("Delete key", f"Delete the {typ} key {escape_name(key)} on {self._where()}. The key and all "
                           "of its data are removed. This cannot be undone.", (*p.lines(), "", p.note),
                           self._typed(), "Delete key", True)
        self._confirm(spec, lambda: self._send(cmd, "Deleted " + escape_name(key), "key_gone"))

    # ---- rename -------------------------------------------------------------------------------------
    def rename(self, key: bytes, typ: str) -> None:
        def check(text: str) -> str:
            try:
                new = from_escaped(text)
            except EscapeError as exc:
                return str(exc)
            return "Enter a new name." if not new else "That is the current name." if new == key else ""
        spec = PromptSpec("Rename key", f"New name for {escape_name(key)}. Use \\xNN for special bytes. The TTL moves "
                          "with the key.", "New key name", escape_name(key), check, "Continue")
        self._prompt(spec, lambda text: self._renamed(key, typ, from_escaped(text)) if text is not None else None)

    def _renamed(self, key: bytes, typ: str, new: bytes) -> None:
        cmd = KeyRename(key, new, typ, "nx")
        p = plan(cmd)
        spec = ConfirmSpec("Rename key", f"Rename {escape_name(key)} to {escape_name(new)} on {self._where()}. If the new "
                           "name is taken, nothing is changed and you will be asked.", (*p.lines(), "", p.note),
                           self._typed(), "Rename", False)
        self._confirm(spec, lambda: self._send(cmd, f"Renamed to {escape_name(new)}", "created", new))

    def _overwrite(self, cmd: KeyRename) -> None:
        again = KeyRename(cmd.key, cmd.new_key, cmd.typ, "overwrite")
        p = plan(again)
        spec = ConfirmSpec("Name already in use",
                           f"{escape_name(cmd.new_key)} already exists on {self._where()}. Nothing was changed. Overwrite "
                           f"replaces it with {escape_name(cmd.key)}; the old value of {escape_name(cmd.new_key)} is lost.",
                           (*p.lines(), "", p.note), self._typed(), "Overwrite", True, decision=True)
        self._confirm(spec, lambda: self._send(again, f"Renamed to {escape_name(cmd.new_key)}", "created", cmd.new_key))

    # ---- duplicate (FR-KEY-018) ----------------------------------------------------------------------
    def duplicate(self, key: bytes, typ: str, ttl: int = -1) -> None:
        def check(text: str) -> str:
            try:
                new = from_escaped(text)
            except EscapeError as exc:
                return str(exc)
            return "Enter a name for the copy." if not new else "That is the current name." if new == key else ""
        spec = PromptSpec("Duplicate key", f"Name for the copy of {escape_name(key)}. Use \\xNN for special bytes.",
                          "Name of the copy", escape_name(key) + ":copy", check, "Continue")
        self._prompt(spec, lambda text: self._duplicate_review(key, typ, from_escaped(text), ttl) if text is not None else None)

    def _duplicate_review(self, key: bytes, typ: str, new: bytes, ttl: int, how: str = "nx") -> None:
        keep = [True]
        cmd = KeyCopy(key, new, typ, how, True)
        p = plan(cmd)
        has_ttl = ttl >= 0

        def chosen(drop: bool) -> None:
            keep[0] = not drop
        spec = ConfirmSpec("Duplicate key", f"Copy {escape_name(key)} to {escape_name(new)} on {self._where()}. If the new "
                           "name is taken, nothing is changed and you will be asked.", (*p.lines(), "", p.note),
                           self._typed(), "Duplicate", False, option="Do not copy the TTL: the copy never expires" if has_ttl else "",
                           on_option=chosen if has_ttl else None)
        self._confirm(spec, lambda: self._send(KeyCopy(key, new, typ, how, keep[0]), "Copied to " + escape_name(new), "created", new))

    def _overwrite_copy(self, cmd: KeyCopy) -> None:
        again = KeyCopy(cmd.key, cmd.new_key, cmd.typ, "overwrite", cmd.keep_ttl)
        p = plan(again)
        spec = ConfirmSpec("Name already in use",
                           f"{escape_name(cmd.new_key)} already exists on {self._where()}. Nothing was changed. Overwrite "
                           f"replaces it with a copy of {escape_name(cmd.key)}; the old value of {escape_name(cmd.new_key)} is lost.",
                           (*p.lines(), "", p.note), self._typed(), "Overwrite", True, decision=True)
        self._confirm(spec, lambda: self._send(again, "Copied to " + escape_name(cmd.new_key), "created", cmd.new_key))

    # ---- TTL ----------------------------------------------------------------------------------------
    def ttl(self, key: bytes, typ: str) -> None:
        def check(text: str) -> str:
            r = parse_ttl(text, int(self._clock() * 1000))
            return r if isinstance(r, str) else ""
        spec = PromptSpec("Set expiry", f"When should {escape_name(key)} expire? " + HINT, "Expiry", "", check, "Continue")

        def answered(text: str | None) -> None:
            if text is None:
                return
            choice = parse_ttl(text, int(self._clock() * 1000))
            if isinstance(choice, TtlChoice):
                self._ttl_review(key, typ, choice)
        self._prompt(spec, answered)

    def _ttl_review(self, key: bytes, typ: str, choice: TtlChoice) -> None:
        cmd = KeyTtl(key, typ, choice.how, choice.ms)
        p = plan(cmd)
        spec = ConfirmSpec(p.summary, f"{escape_name(key)} on {self._where()}: {choice.summary}",
                           (*p.lines(), "", p.note), self._typed(), "Remove expiry" if choice.how == "persist" else "Set expiry",
                           False)
        self._confirm(spec, lambda: self._send(cmd, "Expiry updated", "saved"))

    # ---- sending ------------------------------------------------------------------------------------
    def _send(self, cmd, done_text: str, kind: str, new_key: bytes | None = None) -> None:
        self._watch(self._session.write(cmd), lambda r: self._result(r, cmd, done_text, kind, new_key))

    def _result(self, r: object, cmd, done_text: str, kind: str, new_key: bytes | None) -> None:
        n = self._notify
        name = escape_name(cmd.key)
        if isinstance(r, BaseException):
            n(f"Could not complete: {r}")
        elif isinstance(r, wr.Applied):
            n(done_text)
            self._on_done(kind, new_key or cmd.key)
        elif isinstance(r, wr.Exists):
            self._overwrite_copy(cmd) if isinstance(cmd, KeyCopy) else self._overwrite(cmd)
        elif isinstance(r, wr.Missing):
            n(f"{name} no longer exists. Nothing was changed.")
            self._on_done("key_gone", cmd.key)
        elif isinstance(r, wr.WrongType):
            n(f"{name} is now a {r.actual}, not a {cmd.typ}. Nothing was changed. Reloaded.")
            self._on_done("reload", cmd.key)
        elif isinstance(r, wr.Rejected):
            n(f"The server refused it ({r.code}): {r.message}")
        elif isinstance(r, wr.NotSent):
            n(f"Nothing was changed: {r.reason}")
        elif isinstance(r, wr.OutcomeUnknown):
            n("Connection lost: it may or may not have been applied and will not be sent again. Reload to see the "
              "current state.")
