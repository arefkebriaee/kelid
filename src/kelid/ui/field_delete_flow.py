"""Delete one hash field (FR-HSH-003, SAFE-005, -006). Not a window: it asks the confirm host, writes, then
tells the browser. Qt-free; the confirm dialog it uses has its own view and presenter."""
from __future__ import annotations

from typing import Callable

from kelid.domain import write_results as wr
from kelid.domain.decoders import escape_name
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import HashDelField, plan
from kelid.ui.confirm_dialog_presenter import ConfirmHost, ConfirmSpec
from kelid.ui.edit_targets import EditRequest


class FieldDeleteFlow:
    def __init__(self, session, watch, profile: ConnectionProfile, confirm: ConfirmHost,
                 notify: Callable[[str], None], on_done: Callable[[str, bytes], None]):
        self._session, self._watch, self._profile = session, watch, profile
        self._confirm, self._notify, self._on_done = confirm, notify, on_done

    def start(self, req: EditRequest) -> None:
        cmd = HashDelField(req.key, req.field, req.loaded)
        p = plan(cmd)
        last = req.total == 1
        name = f"{escape_name(req.key)}  ·  {escape_name(req.field)}"
        body = f"Delete field {escape_name(req.field)} from {escape_name(req.key)} on {self._profile.name} ({self._profile.env})."
        if last:
            body += " It is the last field: the key will be deleted too."
        prod = self._profile.env == "prod"
        spec = ConfirmSpec("Delete hash field", body, (*p.lines(), "", p.note),
                           self._profile.name if prod else None, "Delete field", True)
        self._confirm(spec, lambda: self._send(cmd, name))

    def _send(self, cmd: HashDelField, name: str) -> None:
        self._watch(self._session.write(cmd), lambda r: self._result(r, cmd, name))

    def _result(self, r: object, cmd: HashDelField, name: str) -> None:
        n = self._notify
        if isinstance(r, BaseException):
            n(f"Could not delete: {r}")
        elif isinstance(r, wr.Deleted):
            n(f"Deleted {name}" + (" (the key is gone too)" if r.left == 0 else ""))
            self._on_done("key_gone" if r.left == 0 else "saved", cmd.key)
        elif isinstance(r, wr.Conflict):
            n(f"{name} changed since you loaded it, so it was not deleted. Reloaded.")
            self._on_done("reload", cmd.key)
        elif isinstance(r, wr.FieldMissing):
            n(f"{name} was already gone. Nothing was deleted.")
            self._on_done("reload", cmd.key)
        elif isinstance(r, wr.Missing):
            n("The key no longer exists. Nothing was deleted.")
            self._on_done("key_gone", cmd.key)
        elif isinstance(r, wr.WrongType):
            n(f"The key is now a {r.actual}. Nothing was deleted.")
            self._on_done("reload", cmd.key)
        elif isinstance(r, wr.Rejected):
            n(f"The server refused the delete ({r.code}): {r.message}")
        elif isinstance(r, wr.NotSent):
            n(f"Nothing was deleted: {r.reason}")
        elif isinstance(r, wr.OutcomeUnknown):
            n("Connection lost while deleting: it may or may not have been applied and will not be sent again. "
              "Reload to see the current state.")
