"""Delete a stream entry (FR-STM-004) and acknowledge pending entries (FR-STM-009). Not a window: it asks the confirm
host, writes, then tells the browser. Qt-free; the confirm dialog it uses has its own view and presenter."""
from __future__ import annotations

from typing import Callable

from kelid.domain import write_results as wr
from kelid.domain.decoders import escape_name
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import StreamAck, StreamDelete, plan
from kelid.ui.confirm_dialog_presenter import ConfirmHost, ConfirmSpec
from kelid.ui.edit_targets import EditRequest


class StreamWriteFlow:
    def __init__(self, session, watch, profile: ConnectionProfile, confirm: ConfirmHost,
                 notify: Callable[[str], None], on_done: Callable[[str, bytes], None]):
        self._session, self._watch, self._profile = session, watch, profile
        self._confirm, self._notify, self._on_done = confirm, notify, on_done

    def start(self, req: EditRequest) -> None:
        where = f"{escape_name(req.key)} on {self._profile.name} ({self._profile.env})"
        if req.kind == "stream_delete":
            cmd = StreamDelete(req.key, req.field)
            p = plan(cmd)
            self._ask(cmd, "Delete stream entry", f"Delete entry {cmd.entry_id.decode()} from {where}.",
                      (*p.lines(), "", p.note), "Delete entry")
            return
        cmd = StreamAck(req.key, req.field, req.rows)
        p = plan(cmd)
        n = len(cmd.rows)
        # the plan lines stop at 32 arguments, so every entry is listed too (SAFE-005)
        listed = [f"{i.decode()}   {escape_name(c)}   delivered {d}×" for i, c, d in cmd.rows]
        self._ask(cmd, f"Acknowledge {n:,} pending entr{'y' if n == 1 else 'ies'}",
                  f"Group {escape_name(req.field)} of {where}. The entries leave the pending list and will not be "
                  "redelivered. They stay in the stream.", (*p.lines(), "", p.note, "", *listed), f"Acknowledge {n:,}")

    def _ask(self, cmd, title: str, body: str, details: tuple, ok: str) -> None:
        prod = self._profile.env == "prod"
        spec = ConfirmSpec(title, body, details, self._profile.name if prod else None, ok, True)
        self._confirm(spec, lambda: self._watch(self._session.write(cmd), lambda r: self._result(r, cmd)))

    def _offer_check(self, cmd, op: int, why: str) -> None:
        """A lost reply: nothing is resent; the user may ask the server what is there now."""
        body = ("The connection was lost, so it is not known whether this was applied. It will not be sent again. "
                "Check now reads the current state.")
        spec = ConfirmSpec("Outcome unknown", f"{why}{body}", plan(cmd).lines(), None, "Check now", False, decision=True)
        self._confirm(spec, lambda: self._watch(self._session.verify(op), lambda r: self._checked(r, cmd, op)))

    def _checked(self, r: object, cmd, op: int) -> None:
        if isinstance(r, BaseException):
            self._offer_check(cmd, op, f"Could not check yet: {r}. ")
            return
        delete = isinstance(cmd, StreamDelete)
        self._notify({"matches_new": "The entry is no longer in the stream." if delete else
                      "None of these entries is pending any more.",
                      "matches_old": "The entry is still in the stream." if delete else
                      "All of these entries are still pending."}.get(r, "Some of these entries are still pending."))
        self._on_done("reload", cmd.key)

    def _result(self, r: object, cmd) -> None:
        delete = isinstance(cmd, StreamDelete)
        nothing = "Nothing was deleted" if delete else "Nothing was acknowledged"
        done, say = "reload", ""
        if isinstance(r, BaseException):
            say, done = f"Could not {'delete' if delete else 'acknowledge'}: {r}", ""
        elif isinstance(r, wr.EntryDeleted):
            say = f"Deleted entry {cmd.entry_id.decode()}" if r.count else "The entry was already gone. Nothing was deleted."
            done = "saved" if r.count else "reload"
        elif isinstance(r, wr.AckDone):
            say = f"Acknowledged {r.acked:,}" if r.acked == r.asked else \
                (f"Acknowledged {r.acked:,} of {r.asked:,}; the rest had changed hands or were no longer pending.")
            done = "saved"
        elif isinstance(r, wr.GroupMissing):
            say = f"The group no longer exists. {nothing}."
        elif isinstance(r, wr.Missing):
            say, done = f"The key no longer exists. {nothing}.", "key_gone"
        elif isinstance(r, wr.WrongType):
            say = f"The key is now a {r.actual}. {nothing}."
        elif isinstance(r, wr.Rejected):
            say = f"The key is no longer a stream. {nothing}." if r.code == "WRONGTYPE" else \
                f"The server refused the write ({r.code}): {r.message}"
            done = "reload" if r.code == "WRONGTYPE" else ""
        elif isinstance(r, wr.NotSent):
            say, done = f"{nothing}: {r.reason}", ""
        elif isinstance(r, wr.OutcomeUnknown):
            self._notify("Connection lost while writing: it may or may not have been applied and will not be sent again.")
            self._offer_check(cmd, r.op_id, "")
            return
        self._notify(say)
        if done:
            self._on_done(done, cmd.key)
