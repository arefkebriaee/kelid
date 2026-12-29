"""Presenter for adding a stream entry (FR-STM-003). Never touches widgets, never imports Qt."""
from __future__ import annotations

from typing import Callable, Protocol

from kelid.domain import write_results as wr
from kelid.domain.decoders import escape_name
from kelid.domain.edit_codec import EscapeError, from_escaped, text_edit_blocker, to_escaped
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import MAX_STREAM_FIELDS, StreamAdd, Trim, plan, stream_id_problem
from kelid.ui.confirm_dialog_presenter import ConfirmHost, ConfirmSpec

TRIMS = ("", "MAXLEN", "MINID")          # the order of the view's chooser
REFUSED = {"OOM": "The server is out of memory (maxmemory): the entry was not added.",
           "NOPERM": "Your ACL does not allow this command: the entry was not added.",
           "READONLY": "This server is a read-only replica: writes are refused.",
           "WRONGTYPE": "The key is no longer a stream: the entry was not added."}


class AddEntryDialogView(Protocol):
    def set_title(self, label: str, env: str, color: str) -> None: ...
    def set_fields(self, rows: list[list[str]], current: int) -> None: ...
    def set_row(self, index: int, cells: list[str]) -> None: ...
    def set_field(self, name: str, value: str, mode: str) -> None: ...     # the selected field's inputs
    def get_field_name(self) -> str: ...
    def get_field_value(self) -> str: ...
    def get_id_text(self) -> str: ...
    def get_trim(self) -> tuple[int, str, bool]: ...                       # (chooser index, threshold, approximate)
    def set_trim_enabled(self, on: bool) -> None: ...
    def set_remove_enabled(self, on: bool) -> None: ...
    def set_info(self, text: str) -> None: ...
    def show_error(self, text: str) -> None: ...                           # "" clears
    def set_add_enabled(self, on: bool) -> None: ...
    def set_busy(self, busy: bool) -> None: ...
    def set_check_visible(self, on: bool) -> None: ...
    def close_dialog(self, accepted: bool) -> None: ...


class AddEntryDialogPresenter:
    def __init__(self, view: AddEntryDialogView, session, watch, profile: ConnectionProfile, confirm: ConfirmHost,
                 key: bytes, after: bytes, notify: Callable[[str], None], on_done: Callable[[str, bytes], None]):
        self._view, self._session, self._watch, self._profile = view, session, watch, profile
        self._confirm, self._notify, self._on_done = confirm, notify, on_done
        self._key, self._after = key, after or b"0"
        self._rows = [["", "", "text"]]            # name, value text, mode
        self._current = 0
        self._busy = self._closed = False
        self._cmd: StreamAdd | None = None
        self._unknown_op: int | None = None

    def on_opened(self) -> None:
        self._view.set_title(escape_name(self._key), self._profile.env, self._profile.effective_color())
        self._view.set_check_visible(False)
        self._show_rows()
        self._refresh()

    # ---- the fields ---------------------------------------------------------------------------
    def _cells(self, i: int) -> list[str]:
        name, value, _ = self._rows[i]
        lines = value.splitlines()
        preview = lines[0][:200] if lines else ""
        return [name or f"(field {i + 1})", preview + "…" if len(value) > len(preview) else preview]

    def _show_rows(self) -> None:
        self._view.set_fields([self._cells(i) for i in range(len(self._rows))], self._current)
        self._view.set_field(*self._rows[self._current])
        self._view.set_remove_enabled(len(self._rows) > 1)

    def on_field_edited(self) -> None:
        row = self._rows[self._current]
        row[0], row[1] = self._view.get_field_name(), self._view.get_field_value()
        self._view.set_row(self._current, self._cells(self._current))
        self._refresh()

    def on_field_selected(self, index: int) -> None:
        if 0 <= index < len(self._rows) and index != self._current:
            self._current = index
            self._view.set_field(*self._rows[index])
            self._refresh()

    def on_add_field(self) -> None:
        if len(self._rows) < MAX_STREAM_FIELDS:
            self._rows.append(["", "", self._rows[self._current][2]])
            self._current = len(self._rows) - 1
            self._show_rows()
            self._refresh()

    def on_remove_field(self) -> None:
        if len(self._rows) > 1:
            del self._rows[self._current]
            self._current = min(self._current, len(self._rows) - 1)
            self._show_rows()
            self._refresh()

    def on_mode_changed(self, mode: str) -> None:
        row = self._rows[self._current]
        if mode == row[2]:
            return
        try:
            data = row[1].encode("utf-8") if row[2] == "text" else from_escaped(row[1])
        except EscapeError as exc:
            self._view.show_error(str(exc))
            self._view.set_field(*row)
            return
        if mode == "text" and text_edit_blocker(data):
            self._view.show_error(text_edit_blocker(data))
            self._view.set_field(*row)
            return
        row[1], row[2] = data.decode("utf-8") if mode == "text" else to_escaped(data), mode
        self._view.set_field(*row)
        self._view.set_row(self._current, self._cells(self._current))
        self._refresh()

    def on_changed(self) -> None:
        self._refresh()

    # ---- checking the form ---------------------------------------------------------------------
    def _command(self) -> tuple[StreamAdd | None, str]:
        """(command, "") or (None, why it cannot be sent)."""
        fields = []
        for i, (name, value, mode) in enumerate(self._rows):
            if not name:
                return None, "Every field needs a name." if len(self._rows) > 1 else ""
            try:
                fields.append((from_escaped(name), value.encode("utf-8") if mode == "text" else from_escaped(value)))
            except (EscapeError, UnicodeEncodeError) as exc:
                return None, f"Field {i + 1}: {exc}"
        entry_id = self._view.get_id_text().strip().encode() or b"*"
        if stream_id_problem(entry_id):
            return None, stream_id_problem(entry_id)
        index, threshold, approx = self._view.get_trim()
        trim = None
        if TRIMS[index]:
            if not threshold.strip():
                return None, ""
            try:
                trim = Trim(TRIMS[index], threshold.strip().encode(), approx)
            except ValueError as exc:
                return None, str(exc)
        return StreamAdd(self._key, tuple(fields), entry_id, trim, self._after), ""

    def _refresh(self) -> None:
        cmd, why = self._command()
        self._view.set_trim_enabled(self._view.get_trim()[0] != 0)
        self._view.show_error(why)
        self._view.set_add_enabled(cmd is not None and not self._busy)
        size = sum(len(n.encode("utf-8", "replace")) + len(v.encode("utf-8", "replace")) for n, v, _ in self._rows)
        self._view.set_info(f"{len(self._rows):,} field{'s' if len(self._rows) != 1 else ''}, about {size:,} bytes")

    # ---- sending -------------------------------------------------------------------------------
    def on_add(self) -> None:
        cmd, _ = self._command()
        if cmd is None or self._busy:
            return
        p = plan(cmd)
        trims = cmd.trim is not None
        spec = ConfirmSpec(p.summary, f"{escape_name(cmd.key)} on {self._profile.name} ({self._profile.env})",
                           ("Command:", *p.lines(), "", p.note),
                           self._profile.name if trims and self._profile.env == "prod" else None,
                           "Add and trim" if trims else "Add entry", trims, decision=trims)
        self._confirm(spec, lambda: self._send(cmd))

    def _send(self, cmd: StreamAdd) -> None:
        if self._busy:
            return
        self._cmd = cmd
        self._set_busy(True)
        self._watch(self._session.write(cmd), self._on_result)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._view.set_busy(busy)

    def _say(self, text: str) -> None:
        """On the dialog, or as a notice when it was closed while the write was in flight."""
        if self._closed:
            self._notify(text)
        else:
            self._view.show_error(text)

    def _on_result(self, r: object) -> None:
        cmd = self._cmd
        self._set_busy(False)
        if not self._closed:
            self._refresh()
        if isinstance(r, wr.EntryAdded):
            if not self._closed:
                self._view.close_dialog(True)
            self._notify(f"Added entry {r.entry_id.decode('ascii', 'replace')}")
            self._on_done("saved", cmd.key)
        elif isinstance(r, BaseException):
            self._say(f"Could not add the entry: {r}")
        elif isinstance(r, wr.Missing):
            self._say("The stream no longer exists. Nothing was written.")
        elif isinstance(r, wr.Rejected):
            self._say(REFUSED.get(r.code, f"The server refused the entry: {r.message}"))
        elif isinstance(r, wr.NotSent):
            self._say(f"Nothing was written: {r.reason}")
        elif isinstance(r, wr.OutcomeUnknown):
            self._unknown_op = r.op_id
            self._say("Connection lost. The entry may or may not have been added; adding again may duplicate it.")
            if not self._closed:
                self._view.set_check_visible(True)

    def on_check(self) -> None:
        if self._unknown_op is not None:
            self._watch(self._session.verify(self._unknown_op), self._on_checked)

    def _on_checked(self, r: object) -> None:
        if isinstance(r, BaseException):
            self._say(f"Could not check yet: {r}")
            return
        self._unknown_op = None
        self._view.set_check_visible(False)
        self._say({"matches_new": "A matching entry exists in the stream. Close and look before adding again.",
                   "matches_old": "No matching entry was found. Add again if you still want it."}.get(
                       r, "An entry with that ID holds different fields. Close and look at the stream."))

    def on_cancel(self) -> None:
        self._closed = True
        self._view.close_dialog(False)
