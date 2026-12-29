"""Presenter for publishing a Pub/Sub message (FR-PUB-003). Never touches widgets, never imports Qt.

PUBLISH goes over the server's main connection, never the subscriber one, and is never sent twice.
"""
from __future__ import annotations

from typing import Callable, Protocol

from kelid.domain import write_results as wr
from kelid.domain.decoders import escape_name
from kelid.domain.edit_codec import EscapeError, from_escaped, text_edit_blocker, to_escaped
from kelid.domain.profile import ConnectionProfile
from kelid.domain.cli_parser import ParseError, split_args
from kelid.domain.write_commands import Publish, plan
from kelid.ui.confirm_dialog_presenter import ConfirmHost, ConfirmSpec

REFUSED = {"OOM": "The server is out of memory (maxmemory): the message was not published.",
           "NOPERM": "Your ACL does not allow publishing to this channel.",
           "READONLY": "This server is a read-only replica: the message was not published."}


class PublishDialogView(Protocol):
    def set_identity(self, label: str, env: str, color: str) -> None: ...
    def set_channel(self, text: str) -> None: ...
    def get_channel(self) -> str: ...
    def get_message(self) -> str: ...
    def set_message(self, text: str) -> None: ...
    def set_mode(self, mode: str) -> None: ...                  # text | raw
    def set_info(self, text: str) -> None: ...
    def show_status(self, text: str) -> None: ...               # what happened to the last message
    def show_error(self, text: str) -> None: ...                # "" clears
    def set_publish_enabled(self, on: bool) -> None: ...
    def close_dialog(self) -> None: ...


def channel_text(name: bytes) -> str:
    """How a channel name is typed: as is when it is plain text, otherwise quoted like redis-cli."""
    try:
        text = name.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    if text is not None and text.isprintable() and not text.startswith(('"', "'")):
        return text
    return f'"{to_escaped(name)}"'


class PublishDialogPresenter:
    def __init__(self, view: PublishDialogView, session, watch, profile: ConnectionProfile, confirm: ConfirmHost,
                 channel: bytes = b"", notify: Callable[[str], None] = lambda text: None):
        self._view, self._session, self._watch, self._profile = view, session, watch, profile
        self._confirm, self._initial = confirm, channel
        self._mode = "text"
        self._busy = self._closed = False
        self._notify = notify

    def on_opened(self) -> None:
        self._view.set_identity(self._profile.name, self._profile.env, self._profile.effective_color())
        self._view.set_channel(channel_text(self._initial) if self._initial else "")
        self._view.set_mode(self._mode)
        self._view.show_status("")
        self.on_changed()

    def _channel(self) -> bytes | None:
        text = self._view.get_channel()
        if not text:
            return None
        if text.startswith(('"', "'")):
            try:
                parts = split_args(text.encode("utf-8", "surrogateescape"))
            except ParseError:
                return None
            return parts[0] if len(parts) == 1 and parts[0] else None
        return text.encode("utf-8", "surrogateescape")

    def _payload(self) -> tuple[bytes | None, str]:
        text = self._view.get_message()
        try:
            return (text.encode("utf-8") if self._mode == "text" else from_escaped(text)), ""
        except (EscapeError, UnicodeEncodeError) as exc:
            return None, str(exc)

    def on_changed(self) -> None:
        payload, why = self._payload()
        if not why and self._view.get_channel() and self._channel() is None:
            why = "Check the quotes: one channel name."
        self._view.show_error(why)
        self._view.set_info("" if payload is None else f"{len(payload):,} bytes")
        self._view.set_publish_enabled(payload is not None and self._channel() is not None and not self._busy)

    def on_mode_changed(self, mode: str) -> None:
        payload, _ = self._payload()
        if mode == self._mode or payload is None:
            self._view.set_mode(self._mode)
            return
        if mode == "text" and text_edit_blocker(payload):
            self._view.set_mode(self._mode)
            self._view.show_error(text_edit_blocker(payload))
            return
        self._mode = mode
        self._view.set_message(payload.decode("utf-8") if mode == "text" else to_escaped(payload))
        self._view.set_mode(mode)
        self.on_changed()

    def on_publish(self) -> None:
        channel, (payload, _) = self._channel(), self._payload()
        if channel is None or payload is None or self._busy:
            return
        cmd = Publish(channel, payload)
        p = plan(cmd)
        prod = self._profile.env == "prod"
        body = f"Publish {len(payload):,} bytes to {escape_name(channel)} on {self._profile.name} ({self._profile.env})."
        if prod:
            body = "PRODUCTION server. " + body
        spec = ConfirmSpec(p.summary, body, ("Command:", *p.lines(), "", p.note), None, "Publish", False, decision=prod)
        self._confirm(spec, lambda: self._send(cmd))

    def _send(self, cmd: Publish) -> None:
        if self._busy:
            return
        self._busy = True
        self._view.set_publish_enabled(False)
        self._view.show_status("Publishing…")
        self._watch(self._session.write(cmd), self._on_result)

    def _on_result(self, r: object) -> None:
        self._busy = False
        self.on_changed()
        status = error = ""
        if isinstance(r, wr.Published):
            status = "Published. No subscribers received it." if not r.receivers else \
                f"Delivered to {r.receivers:,} subscriber{'s' if r.receivers != 1 else ''} on this node."
        elif isinstance(r, wr.Rejected):
            error = REFUSED.get(r.code, f"The server refused the message: {r.message}")
        elif isinstance(r, wr.NotSent):
            error = f"Nothing was published: {r.reason}"
        elif isinstance(r, wr.OutcomeUnknown):
            error = ("Connection lost. The message may or may not have been delivered; this cannot be checked and it "
                     "will not be sent again.")
        else:
            error = f"Could not publish: {r}"
        if self._closed:                         # closed while sending: the result is still told
            self._notify(status or error)
            return
        self._view.show_status(status)
        if error:
            self._view.show_error(error)

    def on_close(self) -> None:
        self._closed = True
        self._view.close_dialog()
