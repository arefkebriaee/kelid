"""Logic of a server's Pub/Sub window (FR-PUB-001, -004, -005). No PySide.

The view's timer calls ``on_tick``: it applies what the reader thread reported and moves a bounded batch of messages
from the inbox to the log, so a flood never blocks the window."""
from __future__ import annotations

import time
from typing import Callable, Protocol

from kelid.domain.cli_parser import ParseError, split_args
from kelid.domain.decoders import REGISTRY, DecodeOptions, HexDecoder, escape_name, is_binary
from kelid.domain.format import human_size
from kelid.domain.jsonview import format_json
from kelid.domain.profile import ConnectionProfile
from kelid.domain.pubsub import CHANNEL, PATTERN, Filters, Message, MessageLog

PREVIEW_BYTES = 200
DROP_NOTICE_SECONDS = 2.0
WAITING_TEXT = "Waiting for messages. Only messages published from now on appear."
IDLE_TEXT = "Not subscribed. Add a channel or pattern above."
FILTERED_TEXT = "No messages match these filters."


class PubSubView(Protocol):
    def set_identity(self, title: str, env: str, color: str) -> None: ...
    def set_row_formatter(self, cell: Callable[[Message, int], str]) -> None: ...
    def set_state(self, text: str, kind: str) -> None: ...                       # kind: muted | warn | error
    def set_counts(self, received: str, dropped: str, dropping: bool) -> None: ...
    def show_subscriptions(self, labels: list[str], selected: int) -> None: ...
    def set_unsubscribe_enabled(self, one: bool, every: bool) -> None: ...
    def set_pattern_choices(self, labels: list[str], current: int) -> None: ...
    def apply_rows(self, removed: int, added: list) -> None: ...
    def reset_rows(self, rows: list) -> None: ...
    def set_overlay(self, text: str, can_clear_filters: bool) -> None: ...
    def set_footer(self, text: str) -> None: ...
    def set_banner(self, text: str, action: str) -> None: ...                     # "" hides it
    def set_paused(self, paused: bool) -> None: ...
    def set_publish_available(self, on: bool) -> None: ...
    def show_detail(self, meta: str, text: str, mode: str) -> None: ...           # mode "" : nothing selected
    def clear_name_input(self) -> None: ...
    def clear_filter_inputs(self) -> None: ...
    def copy_text(self, text: str) -> None: ...
    def stop_timer(self) -> None: ...


def clock_text(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts)) + f".{int(ts * 1000) % 1000:03d}"


def cell(m: Message, column: int) -> str:
    if column == 0:
        return clock_text(m.ts)
    if m.gap:
        return m.gap if column == 3 else ""
    if column == 1:
        return escape_name(m.channel)
    if column == 2:
        return "-" if m.pattern is None else escape_name(m.pattern)
    text = escape_name(m.payload[:PREVIEW_BYTES])
    return text + "…" if m.size > PREVIEW_BYTES else text


class PubSubPresenter:
    def __init__(self, view: PubSubView, session, profile: ConnectionProfile, log: MessageLog | None = None,
                 clock: Callable[[], float] = time.monotonic, on_close: Callable[[], None] | None = None,
                 publish: Callable[[bytes], None] | None = None):
        self._view, self._session, self._profile = view, session, profile
        self._log = log or MessageLog()
        self._clock, self._on_close = clock, on_close
        self._publish = publish                             # opens the publish dialog with this channel
        self._subs: dict[tuple[str, bytes], str] = {}       # (kind, name) -> pending | active | lost
        self._selected_sub = -1
        self._patterns: list[bytes] = []
        self._filters = Filters()
        self._paused = self._closed = self._lost = False
        self._error = ""                                    # a refusal or failed connect, until the next action
        self._current: Message | None = None
        self._mode = ""                                     # "" = choose by content
        self._detail_text = ""
        self._counts = None
        self._last_drop = -DROP_NOTICE_SECONDS
        self._dropped = 0

    def on_opened(self) -> None:
        p = self._profile
        self._view.set_identity(f"Pub/Sub · {p.name}", p.env, p.effective_color())
        self._view.set_row_formatter(cell)
        self._view.set_pattern_choices(self._pattern_labels(), 0)
        self._view.set_paused(False)
        self._view.set_publish_available(self._publish is not None)
        self._view.set_banner("", "")
        self._view.show_detail("", "", "")
        self._refresh_subs()
        self._refresh_counts()
        self._refresh_status()

    # ---- the timer ----------------------------------------------------------------------------------
    def on_tick(self) -> None:
        if self._closed:
            return
        events = self._session.events()
        for e in events:
            self._on_event(e)
        if not self._paused:
            batch = self._session.inbox.take()
            if batch:
                removed, added = self._log.append(batch)
                self._view.apply_rows(removed, added)
                if self._current is not None and removed:
                    self._render_detail()
        changed = self._refresh_counts()
        if changed or events or self._clock() - self._last_drop < DROP_NOTICE_SECONDS + 0.5:
            self._refresh_status()

    def _on_event(self, e) -> None:
        key = (e.kind, e.name)
        if e.what == "subscribed" and key in self._subs:
            self._subs[key] = "active"
            self._refresh_subs()
        elif e.what == "refused":
            if self._subs.pop(key, None) is not None:
                why = (f"Not allowed to subscribe to \"{escape_name(e.name)}\" (NOPERM). Check this user's channel "
                       "permissions.") if "permission" in e.text.lower() or "NOPERM" in e.text else \
                    f"Could not subscribe to \"{escape_name(e.name)}\": {e.text}"
                self._error = why
                self._refresh_subs()
        elif e.what in ("lost", "failed"):
            self._lost = True
            for k in self._subs:
                self._subs[k] = "lost"
            self._refresh_subs()
            head = "Connection lost." if e.what == "lost" else e.text
            self._view.set_banner(f"{head} Messages published now are not received and cannot be counted.",
                                  "Resubscribe" if self._subs else "")

    # ---- subscriptions --------------------------------------------------------------------------------
    def on_subscribe(self, kind_index: int, text: str) -> None:
        if not text:
            return
        kind = PATTERN if kind_index else CHANNEL
        name = text.encode("utf-8", "surrogateescape")
        if text.startswith(('"', "'")):                     # quoted like redis-cli, so "\xff" can be typed
            try:
                parts = split_args(name)
            except ParseError:
                parts = []
            if len(parts) != 1:
                self._error = "Check the quotes: one channel name at a time."
                self._refresh_status()
                return
            name = parts[0]
        if self._lost:
            self.on_resubscribe()
        if (kind, name) in self._subs:
            self._error = "Already subscribed."
        else:
            self._error = ""
            self._subs[(kind, name)] = "pending"
            self._session.subscribe(kind, name)
            self._view.clear_name_input()
        self._refresh_subs()
        self._refresh_status()

    def on_banner_action(self) -> None:
        if self._lost:
            self.on_resubscribe()

    def on_resubscribe(self) -> None:
        self._lost, self._error = False, ""
        self._view.set_banner("", "")
        for kind, name in list(self._subs):
            self._subs[(kind, name)] = "pending"
            self._session.subscribe(kind, name)
        self._refresh_subs()
        self._refresh_status()

    def on_sub_selected(self, row: int) -> None:
        self._selected_sub = row
        self._view.set_unsubscribe_enabled(0 <= row < len(self._subs), bool(self._subs))

    def on_unsubscribe(self) -> None:
        keys = list(self._subs)
        if 0 <= self._selected_sub < len(keys):
            self._drop_sub(keys[self._selected_sub])
            self._after_unsubscribe()

    def on_unsubscribe_all(self) -> None:
        for key in list(self._subs):
            self._drop_sub(key)
        self._after_unsubscribe()

    def _drop_sub(self, key) -> None:
        if self._subs.pop(key, None) != "lost":
            self._session.unsubscribe(*key)

    def _after_unsubscribe(self) -> None:
        self._error = ""
        self._selected_sub = -1
        if not self._subs:
            self._lost = False
            self._view.set_banner("", "")
        self._refresh_subs()
        self._refresh_status()

    def _refresh_subs(self) -> None:
        labels = []
        for (kind, name), state in self._subs.items():
            tail = {"pending": "  (subscribing…)", "lost": "  (not connected)"}.get(state, "")
            labels.append(f"{kind}  {escape_name(name)}{tail}")
        if self._selected_sub >= len(labels):
            self._selected_sub = -1
        self._view.show_subscriptions(labels, self._selected_sub)
        self._view.set_unsubscribe_enabled(self._selected_sub >= 0, bool(labels))
        patterns = [n for k, n in self._subs if k == PATTERN]
        if self._filters.pattern and self._filters.pattern not in patterns:
            patterns.append(self._filters.pattern)          # keep the chosen filter after unsubscribing
        if patterns != self._patterns:
            self._patterns = patterns
            chosen = self._filters.pattern
            index = 0 if chosen is None else 1 if chosen == b"" else 2 + patterns.index(chosen)
            self._view.set_pattern_choices(self._pattern_labels(), index)

    def _pattern_labels(self) -> list[str]:
        return ["Pattern: all", "Channel subscriptions only"] + [escape_name(n) for n in self._patterns]

    # ---- log controls ----------------------------------------------------------------------------------
    def on_pause_toggled(self, paused: bool) -> None:
        self._paused = paused
        self._view.set_paused(paused)
        self._refresh_status()

    def on_clear(self) -> None:
        self._session.inbox.clear()
        self._log.clear()
        self._current, self._dropped, self._last_drop = None, 0, -DROP_NOTICE_SECONDS
        self._view.reset_rows([])
        self._view.show_detail("", "", "")
        self._refresh_counts()
        self._refresh_status()

    def on_filters_changed(self, channel: str, pattern_index: int, text: str) -> None:
        pattern = None if pattern_index <= 0 else b"" if pattern_index == 1 else \
            self._patterns[pattern_index - 2] if pattern_index - 2 < len(self._patterns) else None
        filters = Filters(channel, pattern, text)
        if filters != self._filters:
            self._filters = filters
            self._view.reset_rows(self._log.set_filters(filters))
            self._refresh_status()

    def on_clear_filters(self) -> None:
        self._view.clear_filter_inputs()
        self.on_filters_changed("", 0, "")

    # ---- the selected message ----------------------------------------------------------------------------
    def on_row_selected(self, row: int) -> None:
        rows = self._log.visible
        if 0 <= row < len(rows) and not rows[row].gap:
            self._current = rows[row]
            self._render_detail()

    def on_mode(self, mode: str) -> None:
        self._mode = mode
        self._render_detail()

    def on_copy(self) -> None:
        if self._current is not None:
            self._view.copy_text(self._detail_text)

    def _render_detail(self) -> None:
        m = self._current
        if m is None:
            return
        data = m.payload
        mode = self._mode or ("hex" if is_binary(data) else "text")
        if mode == "hex":
            text = HexDecoder().decode(data, DecodeOptions(hex_rows=len(data) // 16 + 1)).text
        elif mode == "json":
            result = format_json(data, complete=not m.truncated, minify=False)
            text = result.text if result.ok else REGISTRY["text"].decode(data, DecodeOptions()).text
        else:
            text = REGISTRY[mode].decode(data, DecodeOptions()).text
        self._detail_text = text
        if m.truncated:
            text += f"\n\n[truncated: first {human_size(len(data))} of {human_size(m.size)} kept]"
        how = "channel subscription" if m.pattern is None else f"pattern {escape_name(m.pattern)}"
        meta = f"{escape_name(m.channel)} · {how} · {human_size(m.size)} · {clock_text(m.ts)}"
        if not self._log.holds(m):
            meta += " · no longer in the log"
        self._view.show_detail(meta, text, mode)

    def on_publish(self) -> None:
        if self._publish is None or self._closed:
            return
        channel = self._current.channel if self._current is not None else b""
        keys = list(self._subs)
        if not channel and 0 <= self._selected_sub < len(keys) and keys[self._selected_sub][0] == CHANNEL:
            channel = keys[self._selected_sub][1]               # never a pattern: it is not a channel name
        self._publish(channel)

    # ---- status ------------------------------------------------------------------------------------------
    def _refresh_counts(self) -> bool:
        c = self._session.inbox.counts()
        if c.dropped > self._dropped:
            self._last_drop = self._clock()
        self._dropped = c.dropped
        if c == self._counts:
            return False
        self._counts = c
        self._view.set_counts(f"Received {c.received:,}", f"Dropped {c.dropped:,}", c.dropped > 0)
        return True

    def _refresh_status(self) -> None:
        c = self._session.inbox.counts()
        rows = self._log.visible
        if self._error:
            state = (self._error, "error")
        elif self._lost:
            state = ("Not connected", "error")
        elif self._paused:
            state = (f"Paused · {c.waiting:,} new messages waiting; the oldest are dropped past the limit", "warn")
        elif self._clock() - self._last_drop < DROP_NOTICE_SECONDS:
            state = ("Too many messages to show. Some are being skipped.", "warn")
        elif not self._subs:
            state = ("", "muted")            # the message area already says so
        elif "pending" in self._subs.values():
            state = ("Subscribing…", "muted")
        else:
            state = ("Subscribed", "muted")
        self._view.set_state(*state)
        if rows:
            self._view.set_overlay("", False)
        elif len(self._log) and self._filters.active:
            self._view.set_overlay(FILTERED_TEXT, True)
        else:
            self._view.set_overlay(WAITING_TEXT if self._subs and not self._lost else IDLE_TEXT, False)
        total = self._log.messages
        matching = sum(1 for m in rows if not m.gap) if self._filters.active else total
        left = f"{matching:,} of {total:,} messages match" if self._filters.active else f"{total:,} messages"
        if self._log.aged_out:
            left += " · oldest removed"
        self._view.set_footer(left)

    # ---- closing ------------------------------------------------------------------------------------------
    def on_closed(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._session.stop()
        self._view.stop_timer()
        if self._on_close is not None:
            self._on_close()
