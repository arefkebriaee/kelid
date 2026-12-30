"""Presenter for creating a string key and editing a string value (R2-B; FR-STR-002..006, FR-VAL-005, -007, -015,
FR-KEY-024, SAFE-005, -009). Never touches widgets, never imports Qt. All writes go through Session.write."""
from __future__ import annotations

from typing import Callable, Protocol

from kelid.domain import write_results as wr
from kelid.domain.decoders import escape_name
from kelid.domain.jsonview import format_json, reindent
from kelid.domain.edit_codec import (EscapeError, byte_summary, from_escaped, text_diff, text_edit_blocker,
                                     to_escaped)
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import (HashSetField, ListSet, SaveString, WriteCommand, ZsetSetScore, plan)
from kelid.ui.edit_targets import CreateTarget, EditRequest, target_for
from kelid.ui.confirm_dialog_presenter import ConfirmHost, ConfirmSpec
from kelid.ui.conflict_dialog_presenter import ConflictHost, ConflictSpec

MAX_EDIT_BYTES = 16 * 1024 * 1024
REJECTED = {"OOM": "The server is out of memory (maxmemory): the value was not saved.",
            "NOPERM": "Your ACL does not allow this command: the value was not saved.",
            "READONLY": "This server is a read-only replica: writes are refused.",
            "WRONGTYPE": "The key is not a string: the value was not saved."}


class EditDialogView(Protocol):
    def set_mode_options(self, text_enabled: bool, reason: str) -> None: ...
    def set_mode(self, mode: str) -> None: ...                       # text | raw
    def set_format_visible(self, visible: bool) -> None: ...         # the JSON Format button
    def replace_text(self, text: str) -> None: ...                   # undoable
    def set_title(self, title: str, label: str, editable_key: bool) -> None: ...
    def set_field_visible(self, visible: bool) -> None: ...          # the field-name input
    def get_field_text(self) -> str: ...
    def set_type_options(self, types: list[str]) -> None: ...       # [] hides the type chooser
    def get_type(self) -> str: ...
    def set_text(self, text: str) -> None: ...
    def get_text(self) -> str: ...
    def get_key_text(self) -> str: ...
    def get_ttl_text(self) -> str: ...
    def set_ttl_visible(self, visible: bool) -> None: ...
    def set_info(self, text: str) -> None: ...
    def show_error(self, text: str) -> None: ...                     # "" clears
    def set_save_enabled(self, enabled: bool) -> None: ...
    def set_busy(self, busy: bool) -> None: ...
    def set_check_visible(self, visible: bool) -> None: ...          # "Check now" after an unknown outcome
    def close_dialog(self, accepted: bool) -> None: ...


Watch = Callable[[object, Callable[[object], None]], None]


class EditDialogPresenter:
    def __init__(self, view: EditDialogView, session, watch: Watch, profile: ConnectionProfile,
                 confirm: ConfirmHost, conflict: ConflictHost, request: EditRequest | None,
                 on_done: Callable[[str, bytes], None]):
        """request None (or kind 'create') = a new key. on_done(kind, key): 'saved' | 'created' | 'reload'."""
        self._view, self._session, self._watch, self._profile = view, session, watch, profile
        self._confirm, self._conflict, self._on_done = confirm, conflict, on_done
        self._t = target_for(request)
        self._create = self._t.create
        self._loaded = self._t.loaded
        self._mode = "text"
        self._pending: WriteCommand | None = None
        self._unknown_op: int | None = None
        self._busy = False

    # ---- opening --------------------------------------------------------------------------------
    def on_opened(self) -> None:
        v, t = self._view, self._t
        base = b"" if t.loaded is None else t.loaded
        blocker = text_edit_blocker(base) or (f"The value is larger than {MAX_EDIT_BYTES // 2**20} MiB."
                                              if len(base) > MAX_EDIT_BYTES else "")
        v.set_mode_options(not blocker, blocker)
        v.set_title(t.title, t.label, t.needs_key)
        v.set_type_options(list(t.types))
        v.set_field_visible(t.needs_field)
        v.set_ttl_visible(t.create)
        self._mode = "raw" if blocker else "text"
        v.set_mode(self._mode)
        v.set_text(base.decode("utf-8") if self._mode == "text" else to_escaped(base))
        if self._mode == "text" and v.get_text() != base.decode("utf-8"):   # the widget rewrote something: never edit as text
            self._mode = "raw"
            v.set_mode_options(False, "The text box would rewrite this value; use the raw-bytes editor.")
            v.set_mode("raw")
            v.set_text(to_escaped(base))
        self._refresh()

    def on_format(self) -> None:
        """Re-indent the JSON in the text box (FR-VAL-022). Nothing is written until the save is confirmed."""
        if self._mode != "text" or self._busy:
            return
        text = self._view.get_text()
        result = format_json(text.encode("utf-8"), complete=True)
        if not result.ok:
            why = ("it is too large" if "too-large" in result.notes else
                   f"{result.error.msg} at line {result.error.line}, column {result.error.col}" if result.error
                   else "it is empty")
            self._view.show_error(f"Cannot format: not valid JSON ({why}).")
            return
        self._view.replace_text(reindent(text.removeprefix("\ufeff")) if not text.startswith("\ufeff")
                                else "\ufeff" + reindent(text[1:]))
        self._refresh()

    def on_type_changed(self, type_: str) -> None:
        if type_ in self._t.types:
            self._t.type = type_
            self._view.set_field_visible(self._t.needs_field)
            self._refresh()

    # ---- editing --------------------------------------------------------------------------------
    def on_mode_changed(self, mode: str) -> None:
        if mode == self._mode:
            return
        data = self._value()
        if data is None:
            self._view.set_mode(self._mode)                                 # keep the old mode, error is shown
            return
        if mode == "text":
            blocker = text_edit_blocker(data)
            if blocker:
                self._view.show_error(blocker)
                self._view.set_mode(self._mode)
                return
            self._view.set_text(data.decode("utf-8"))
            if self._view.get_text() != data.decode("utf-8"):
                self._view.show_error("The text box would rewrite this value; use the raw-bytes editor.")
                self._view.set_text(to_escaped(data))
                self._view.set_mode("raw")
                return
        else:
            self._view.set_text(to_escaped(data))
        self._mode = mode
        self._view.set_mode(mode)
        self._refresh()

    def on_text_changed(self) -> None:
        self._refresh()

    def _value(self) -> bytes | None:
        text = self._view.get_text()
        if self._mode == "text":
            return text.encode("utf-8")
        try:
            return from_escaped(text)
        except EscapeError as exc:
            self._view.show_error(str(exc))
            self._view.set_save_enabled(False)
            return None

    def _ttl_ms(self) -> int | None | bool:
        """None = no TTL, int = milliseconds, False = invalid text."""
        t = self._view.get_ttl_text().strip()
        if not t:
            return None
        try:
            n = float(t)
        except ValueError:
            return False
        return int(n * 1000) if n > 0 else False

    def _name_bytes(self, text: str) -> bytes | None:
        try:
            return from_escaped(text) or None
        except EscapeError:
            return None

    def _key_bytes(self) -> bytes | None:
        return self._name_bytes(self._view.get_key_text())

    def _field_bytes(self) -> bytes | None:
        return self._name_bytes(self._view.get_field_text())

    def _refresh(self) -> None:
        v = self._view
        v.set_format_visible(self._mode == "text")
        data = self._value()
        if data is None:
            return
        v.show_error("")
        problems = []
        if len(data) > MAX_EDIT_BYTES:
            problems.append("The value is larger than 16 MiB.")
        if self._t.needs_field and self._field_bytes() is None:
            problems.append("Enter a field name (use \\xNN for special bytes).")
        check = getattr(self._t, "check", None)
        if check is not None and check(data):
            problems.append(check(data))
        if self._create:
            if self._key_bytes() is None:
                problems.append("Enter a key name (use \\xNN for special bytes).")
            if self._ttl_ms() is False:
                problems.append("TTL must be a positive number of seconds, or empty.")
            info = f"{len(data):,} bytes"
            ok = not problems
        elif self._loaded is None:                                    # adding a field
            info = f"{len(data):,} bytes"
            ok = not problems
        else:
            s = byte_summary(self._loaded, data)
            info = "No changes" if s["identical"] else (
                f"{s['old_size']:,} → {s['new_size']:,} bytes · first change at byte {s['first_diff']:,}")
            ok = not problems and not s["identical"]
        v.set_info(info)
        if problems:
            v.show_error(" ".join(problems))
        v.set_save_enabled(ok and not self._busy)

    # ---- saving ---------------------------------------------------------------------------------
    def on_save(self) -> None:
        data = self._value()
        if data is None or self._busy:
            return
        t = self._t
        if t.create:
            key, ttl, field = self._key_bytes(), self._ttl_ms(), self._field_bytes()
            if key is None or ttl is False or (t.needs_field and field is None):
                return
            cmd = t.create_command(key, field, data, ttl)
        else:
            if self._loaded is not None and data == self._loaded:
                return
            field = self._field_bytes() if t.needs_field else None
            if t.needs_field and field is None:
                return
            cmd = t.command(field, data, None)
        self._review(cmd, data, self._loaded or b"")

    def _review(self, cmd: WriteCommand, new: bytes, old: bytes) -> None:
        """SAFE-005 / -009: the diff and the exact command first; typed profile name on prod."""
        p = plan(cmd)
        details = []
        if isinstance(cmd, (SaveString, HashSetField, ZsetSetScore, ListSet)) and getattr(cmd, "loaded", None) is not None:
            s = byte_summary(old, new)
            details += [f"Bytes: {s['old_size']:,} → {s['new_size']:,}; first change at byte {s['first_diff']:,}", ""]
            details += text_diff(old, new)
            details += [""]
        details += ["Command:", *p.lines()]
        if p.note:
            details += ["", p.note]
        prod = self._profile.env == "prod"
        spec = ConfirmSpec(p.summary, f"{self._target_name(cmd)} on {self._profile.name} ({self._profile.env})",
                           tuple(details), self._profile.name if prod else None,
                           "Overwrite" if p.destructive else "Save", p.destructive)
        self._confirm(spec, lambda: self._send(cmd))

    @staticmethod
    def _target_name(cmd) -> str:
        f = getattr(cmd, "field", None)
        return escape_name(cmd.key) + (f"  ·  {escape_name(f)}" if f is not None else "")

    def _send(self, cmd: WriteCommand) -> None:
        self._pending = cmd
        self._set_busy(True)
        self._watch(self._session.write(cmd), self._on_result)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._view.set_busy(busy)
        if not busy:
            self._refresh()

    def _on_result(self, r: object) -> None:
        v, cmd = self._view, self._pending
        self._set_busy(False)
        if isinstance(r, BaseException):
            v.show_error(f"Could not save: {r}")
            return
        if isinstance(r, wr.Applied):
            v.close_dialog(True)
            self._on_done(self._t.done_kind, cmd.key)
        elif isinstance(r, wr.Exists):
            self._exists(cmd)
        elif isinstance(r, wr.FieldMissing):
            v.show_error("The field or member was removed by someone else. Nothing was written. Close and reload.")
            v.set_save_enabled(False)
        elif isinstance(r, wr.ListChanged):
            v.show_error(f"The list changed since you loaded it (it has {r.length:,} elements now). Nothing was "
                         "written. Close and reload.")
            v.set_save_enabled(False)
        elif isinstance(r, wr.Present):
            v.show_error("That member is already in the set. Nothing was written.")
        elif isinstance(r, wr.Conflict):
            self._conflicted(cmd, r.current)
        elif isinstance(r, wr.Missing):
            self._missing(cmd)
        elif isinstance(r, wr.WrongType):
            v.show_error(f"The key is now a {r.actual}. Your edit was not saved.")
            v.set_save_enabled(False)
        elif isinstance(r, wr.Rejected):
            v.show_error(REJECTED.get(r.code, f"The server refused the write: {r.message}"))
        elif isinstance(r, wr.NotSent):
            v.show_error(f"Nothing was written: {r.reason}")
        elif isinstance(r, wr.OutcomeUnknown):
            self._unknown_op = r.op_id
            v.show_error("Connection lost while saving. The write may or may not have been applied; it will not be "
                         "sent again. Use “Check now” after the connection is back.")
            v.set_check_visible(True)

    # ---- the non-happy paths --------------------------------------------------------------------
    def _exists(self, cmd) -> None:
        over = self._t.overwrite(cmd)
        if over is None:
            self._view.show_error(f"{escape_name(cmd.key)} already exists. Nothing was written. Pick another name.")
            return
        p = plan(over)
        prod = self._profile.env == "prod"
        spec = ConfirmSpec("Key already exists",
                           f"{escape_name(cmd.key)} already exists. Nothing was written. Overwrite replaces its value "
                           "and removes any TTL; if it is another type, that type is lost.",
                           tuple(p.lines()), self._profile.name if prod else None, "Overwrite", True, decision=True)
        self._confirm(spec, lambda: self._send(over))

    def _conflicted(self, cmd, current: bytes) -> None:
        old = getattr(cmd, "loaded", None) or b""
        spec = ConflictSpec(self._target_name(cmd), old, current, cmd.value)

        def chosen(choice: str) -> None:
            if choice == "reload":
                self._view.close_dialog(False)
                self._on_done("reload", cmd.key)
            elif choice == "overwrite":                       # a new compare against what is stored now, previewed first
                again = self._t.rebase(cmd, current)
                self._loaded = current
                self._review(again, cmd.value, current)
        self._conflict(spec, chosen)

    def _missing(self, cmd) -> None:
        again = self._t.recreate(cmd)
        if again is None:
            self._view.show_error("The key no longer exists. Nothing was written. Close and refresh the list.")
            self._view.set_save_enabled(False)
            return
        prod = self._profile.env == "prod"
        spec = ConfirmSpec("The key no longer exists",
                           f"{escape_name(cmd.key)} expired or was deleted. Nothing was written. Re-create it with your "
                           "value (no TTL), or discard.", tuple(plan(again).lines()),
                           self._profile.name if prod else None, "Re-create", False, decision=True)
        self._confirm(spec, lambda: self._send(again))

    def on_check(self) -> None:
        if self._unknown_op is None:
            return
        op = self._unknown_op
        self._watch(self._session.verify(op), lambda r: self._on_checked(r))

    def _on_checked(self, r: object) -> None:
        v = self._view
        if isinstance(r, BaseException):
            v.show_error(f"Could not check yet: {r}")
            return
        self._unknown_op = None
        v.set_check_visible(False)
        if r == "matches_new":
            v.close_dialog(True)
            self._on_done(self._t.done_kind, self._pending.key)
        elif r == "matches_old":
            v.show_error("The write was not applied. Your edit is still here; save again if you still want it.")
        else:
            v.show_error("The value is different from both versions: someone else changed it. Reload to see it.")

    def on_cancel(self) -> None:
        self._view.close_dialog(False)
