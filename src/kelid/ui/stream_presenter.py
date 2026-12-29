"""Presenter for the stream viewer: entries, summary, groups, consumers and pending entries. No Qt.

Read only. Every reply is matched to the request that asked for it, so a late one is dropped.
"""
from __future__ import annotations

from typing import Callable, Protocol

from kelid.domain import streams as st
from kelid.domain.decoders import (REGISTRY, DecodeOptions, HexDecoder, escape_bytes, escape_name, is_binary,
                                   reveal_bidi)
from kelid.domain.format import human_size
from kelid.domain.jsonview import format_json
from kelid.services.connection_tester import classify_error
from kelid.ui.edit_targets import EditRequest
from kelid.services.stream_reads import MAX_GROUP_ROWS

Watch = Callable[[object, Callable[[object], None]], None]
VALUE_MODES = ["raw", "text", "hex", "json"]
PREVIEW_FIELDS = 6
PREVIEW_BYTES = 60
CELL_BYTES = 200
MAX_FIELD_ROWS = 1000
VIEW_BYTES = 1 << 20          # the value box shows the first MiB of a field


class StreamView(Protocol):
    def set_tab(self, name: str) -> None: ...
    def set_write_actions(self, add: bool, delete_shown: bool, delete: bool, marked: int) -> None: ...
    def set_notice(self, text: str) -> None: ...
    def show_entries(self, rows: list[list[str]], raw_ids: list[str]) -> None: ...
    def select_entry(self, row: int) -> None: ...
    def set_entries_footer(self, left: str, newest: bool, newer: bool, older: bool) -> None: ...
    def set_range(self, start: str, end: str) -> None: ...
    def set_filter_text(self, text: str) -> None: ...
    def set_dates(self, on: bool) -> None: ...
    def show_fields(self, where: str, rows: list[list[str]], note: str) -> None: ...     # where: entries | pending
    def show_value(self, where: str, text: str, mode: str) -> None: ...
    def show_summary(self, rows: list[list[str]]) -> None: ...
    def show_groups(self, rows: list[list[str]], note: str) -> None: ...
    def show_group(self, name: str) -> None: ...                                          # "" = the group list
    def set_group_tab(self, name: str) -> None: ...
    def show_consumers(self, rows: list[list[str]], note: str) -> None: ...
    def set_pending_filters(self, summary: str, consumers: list[str], selected: int, idle: str,
                            idle_enabled: bool, idle_tip: str) -> None: ...
    def show_pending(self, rows: list[list[str]], left: str, can_prev: bool, can_next: bool) -> None: ...


def duration(ms: int | None) -> str:
    if ms is None:
        return "—"
    if ms < 1000:
        return f"{ms} ms"
    for limit, unit, div in ((120, "s", 1000), (120, "min", 60_000), (48, "h", 3_600_000)):
        if ms / div < limit:
            return f"{ms // div} {unit}"
    return f"{ms // 86_400_000} d"


def _number(v: int | None) -> str:
    return "—" if v is None else f"{v:,}"


def _cell(data: bytes, limit: int = CELL_BYTES) -> str:
    text = reveal_bidi(escape_bytes(data[:limit]))
    return text + "…" if len(data) > limit else text


def preview(entry: st.Entry) -> str:
    """One line for the list. Each name and value is isolated so right-to-left text cannot reorder the rest."""
    parts = [f"\u2068{escape_name(k[:PREVIEW_BYTES])}\u2069=\u2068{_cell(v, PREVIEW_BYTES)}\u2069"
             for k, v in entry.fields[:PREVIEW_FIELDS]]
    more = len(entry.fields) - PREVIEW_FIELDS
    return " · ".join(parts) + (f" · +{more} more" if more > 0 else "")


class _Detail:
    """The selected entry's fields and the selected field's value."""
    def __init__(self):
        self.entry: st.Entry | None = None
        self.field = 0
        self.mode = ""


class StreamPresenter:
    def __init__(self, view: StreamView, session, watch: Watch):
        self._view = view
        self._session = session
        self._watch = watch
        self._available = True
        self._tokens: dict[str, int] = {}
        self._dates = False
        self._edit_host = None            # edit_host(EditRequest): opens the add dialog or the delete / ack flow
        self._clear_state()

    def _clear_state(self) -> None:
        self._key = b""
        self._tab = "entries"
        self._lo = self._hi = ""
        self._older_than: st.StreamId | None = None
        self._newer_than: st.StreamId | None = None
        self._page = st.EntryPage(())
        self._filter = ""
        self._shown_idx: list[int] = []
        self._detail = {"entries": _Detail(), "pending": _Detail()}
        self._group_rows: list[st.Group] = []
        self._group: bytes | None = None
        self._group_tab = "consumers"
        self._consumer_rows: list[st.Consumer] = []
        self._pending_names: list[bytes] = []
        self._pending_consumer: bytes | None = None
        self._pending_idle = ""
        self._pending_starts: list[st.StreamId | None] = [None]
        self._pending_page = st.PendingPage((), None)
        self._pending_total: int | None = None
        self._marked: list[int] = []        # pending rows selected for Acknowledge

    # ---- called by the value panel presenter -------------------------------
    def open(self, key: bytes) -> None:
        self.reset()
        self._key = key
        self._view.set_range("", "")
        self._view.set_filter_text("")
        self._view.set_dates(self._dates)
        self._view.set_notice("")
        self._view.set_tab("entries")
        self._view.show_group("")
        self._update_actions()
        self._load_entries()

    def reload(self) -> None:
        """Read what is on screen again, keeping tab, range, filters and page."""
        if not self._key:
            return
        self._view.set_notice("")
        if self._tab == "summary":
            self._load_summary()
        elif self._tab == "entries":
            self._load_entries()
        elif self._group is None:
            self._load_groups()
        else:
            self._load_group()

    def reset(self) -> None:
        for area in list(self._tokens):
            self._tokens[area] += 1
        self._clear_state()

    def set_available(self, available: bool) -> None:
        self._available = available
        self._update_actions()

    # ---- writes: the dialogs and flows live elsewhere ------------------------------------
    def set_edit_host(self, host) -> None:
        self._edit_host = host
        self._update_actions()

    def _can_write(self) -> bool:
        return bool(self._key) and self._available and self._edit_host is not None

    def _update_actions(self) -> None:
        can = self._can_write()
        entries = self._tab == "entries"
        marked = len(self._marked) if self._group is not None and self._group_tab == "pending" else 0
        self._view.set_write_actions(can and not self._page.missing, entries,
                                     can and entries and self._detail["entries"].entry is not None,
                                     marked if can else 0)

    def on_add_entry(self) -> None:
        if self._can_write() and not self._page.missing:
            newest = str(self._page.entries[0].id).encode() if self._page.entries else b"0"
            self._edit_host(EditRequest("stream_add", self._key, loaded=newest))

    def on_delete_entry(self) -> None:
        entry = self._detail["entries"].entry
        if self._can_write() and self._tab == "entries" and entry is not None:
            self._edit_host(EditRequest("stream_delete", self._key, str(entry.id).encode()))

    def on_pending_marked(self, rows: list[int]) -> None:
        self._marked = [r for r in rows if 0 <= r < len(self._pending_page.rows)]
        self._update_actions()

    def on_acknowledge(self) -> None:
        if not (self._can_write() and self._group is not None and self._group_tab == "pending" and self._marked):
            return
        picked = [self._pending_page.rows[r] for r in self._marked]
        self._edit_host(EditRequest("stream_ack", self._key, self._group,
                                    rows=tuple((str(p.id).encode(), p.consumer, p.deliveries) for p in picked)))

    # ---- requests -----------------------------------------------------------
    def _ask(self, area: str, make_future: Callable[[], object], done: Callable[[object], None]) -> None:
        if not self._available:
            self._view.set_notice("Not connected. The data shown was read earlier.")
            return
        token = self._tokens[area] = self._tokens.get(area, 0) + 1

        def receive(result: object) -> None:
            if token != self._tokens.get(area):
                return
            if isinstance(result, BaseException):
                self._failed(result)
            else:
                done(result)
        self._watch(make_future(), receive)

    def _failed(self, exc: BaseException) -> None:
        text = str(exc)
        if "NOPERM" in text or type(exc).__name__ == "NoPermissionError":
            self._view.set_notice(f"Not allowed: {text}")
        elif "WRONGTYPE" in text:
            self._view.set_notice("This key is no longer a stream. Press Reload.")
        elif "NOGROUP" in text:
            self.on_back()
            self._view.set_notice("This group no longer exists.")
        elif "no such key" in text:
            self._view.set_notice("This key no longer exists.")
        else:
            label, message = classify_error(exc)
            self._view.set_notice(f"Could not read ({label}): {message}")

    # ---- tabs ----------------------------------------------------------------
    def on_tab(self, name: str) -> None:
        if not self._key or name == self._tab:
            self._view.set_tab(self._tab)
            return
        self._tab = name
        self._view.set_tab(name)
        self._view.set_notice("")
        self._update_actions()
        if name == "summary":
            self._load_summary()
        elif name == "groups" and self._group is None:
            self._load_groups()

    # ---- entries ---------------------------------------------------------------
    def _load_entries(self) -> None:
        self._view.set_entries_footer("Reading…", False, False, False)
        key, lo, hi, older, newer = self._key, self._lo, self._hi, self._older_than, self._newer_than
        self._ask("entries", lambda: self._session.stream_entries(key, lo, hi, older, newer), self._on_entries)

    def _on_entries(self, page: object) -> None:
        previous = self._detail["entries"].entry
        self._page = page                                               # type: ignore[assignment]
        if not self._page.has_newer:                                    # the newest page: stay there on reload
            self._older_than = self._newer_than = None
        self._view.set_notice("This key no longer exists." if self._page.missing else "")
        self._render_entries(previous.id if previous else None)

    def _render_entries(self, keep: st.StreamId | None = None) -> None:
        entries = self._page.entries
        needle = self._filter.casefold()
        self._shown_idx = [i for i, e in enumerate(entries)
                           if not needle or any(needle in escape_bytes(part).casefold()
                                                for pair in e.fields for part in pair) or needle in str(e.id)]
        shown = [entries[i] for i in self._shown_idx]
        self._view.show_entries([[e.id.utc_text() if self._dates else str(e.id), str(len(e.fields)), preview(e)]
                                 for e in shown], [str(e.id) for e in shown])
        if shown:
            row = next((n for n, e in enumerate(shown) if e.id == keep), 0)
            self._view.select_entry(row)
            self._show_entry("entries", shown[row])
        else:
            self._show_entry("entries", None)
        if not entries:
            left = "No entries in this range" if self._lo or self._hi else \
                "No older entries" if self._older_than else "Stream is empty"
        elif needle:
            left = f"{len(shown):,} matches in {len(entries):,} loaded entries"
        else:
            left = f"{len(entries):,} entries · newest first"
        p = self._page
        self._view.set_entries_footer(left, p.has_newer, p.has_newer and bool(entries), p.has_older)

    def on_newest(self) -> None:
        self._older_than = self._newer_than = None
        self._load_entries()

    def on_newer(self) -> None:
        if self._page.has_newer and self._page.entries:
            self._newer_than, self._older_than = self._page.entries[0].id, None
            self._load_entries()

    def on_older(self) -> None:
        if self._page.has_older and self._page.entries:
            self._older_than, self._newer_than = self._page.entries[-1].id, None
            self._load_entries()

    def on_apply_range(self, start: str, end: str) -> None:
        try:
            lo, hi = st.parse_bound(start), st.parse_bound(end)
        except ValueError as exc:
            self._view.set_notice(str(exc))
            return
        self._lo, self._hi = lo, hi
        self._older_than = self._newer_than = None
        self._view.set_notice("")
        self._load_entries()

    def on_clear_range(self) -> None:
        self._view.set_range("", "")
        self.on_apply_range("", "")

    def on_dates_toggled(self, on: bool) -> None:
        self._dates = on
        if self._key:
            entry = self._detail["entries"].entry
            self._render_entries(entry.id if entry else None)
            if self._pending_page.rows:
                self._render_pending()

    def on_filter_changed(self, text: str) -> None:
        if text != self._filter:
            self._filter = text
            entry = self._detail["entries"].entry
            self._render_entries(entry.id if entry else None)

    def on_entry_selected(self, row: int) -> None:
        if 0 <= row < len(self._shown_idx):
            self._show_entry("entries", self._page.entries[self._shown_idx[row]])

    # ---- one entry's fields and value ------------------------------------------------
    def _show_entry(self, where: str, entry: st.Entry | None, note: str = "") -> None:
        d = self._detail[where]
        same = d.entry is not None and entry is not None and d.entry.id == entry.id
        d.entry, d.field = entry, d.field if same and d.field < len(entry.fields) else 0
        if where == "entries":
            self._update_actions()
        if entry is None:
            self._view.show_fields(where, [], note)
            self._view.show_value(where, "", "text")
            return
        fields = entry.fields[:MAX_FIELD_ROWS]
        extra = len(entry.fields) - len(fields)
        self._view.show_fields(where, [[_cell(k), _cell(v)] for k, v in fields],
                               f"{extra:,} more fields are not shown" if extra else "")
        self._render_value(where)

    def on_field_selected(self, where: str, row: int) -> None:
        d = self._detail[where]
        if d.entry is not None and 0 <= row < len(d.entry.fields):
            d.field = row
            self._render_value(where)

    def on_mode_changed(self, where: str, mode: str) -> None:
        if mode in VALUE_MODES:
            self._detail[where].mode = mode
            self._render_value(where)

    def _render_value(self, where: str) -> None:
        d = self._detail[where]
        if d.entry is None or not d.entry.fields:
            self._view.show_value(where, "", d.mode or "text")
            return
        data = d.entry.fields[d.field][1]
        shown = data[:VIEW_BYTES]
        mode = d.mode or ("hex" if is_binary(data[:65536]) else "text")
        if mode == "hex":
            text = HexDecoder().decode(shown, DecodeOptions(hex_rows=VIEW_BYTES // 16)).text
        elif mode == "json":
            result = format_json(shown, complete=len(shown) == len(data), minify=False)
            text = result.text if result.ok else REGISTRY["text"].decode(shown, DecodeOptions()).text
        else:
            text = REGISTRY[mode].decode(shown, DecodeOptions()).text
        if len(shown) < len(data):
            text += f"\n\n[first {human_size(len(shown))} of {human_size(len(data))}]"
        self._view.show_value(where, text, mode)

    # ---- summary ---------------------------------------------------------------------
    def _load_summary(self) -> None:
        key = self._key
        self._ask("summary", lambda: self._session.stream_summary(key), self._on_summary)

    def _on_summary(self, s: object) -> None:
        def when(i: st.StreamId | None) -> str:
            return "—" if i is None else f"{i}   ({i.utc_text()} UTC)"
        rows = [["Length", _number(s.length)], ["First entry", when(s.first_id)],       # type: ignore[attr-defined]
                ["Last entry", when(s.last_id)], ["Last generated ID", when(s.last_generated_id)],
                ["Groups", _number(s.groups)]]                                          # type: ignore[attr-defined]
        if s.entries_added is not None:                                                 # type: ignore[attr-defined]
            rows.append(["Entries ever added", _number(s.entries_added)])
        if s.max_deleted_id is not None:                                                # type: ignore[attr-defined]
            rows.append(["Highest deleted ID", when(s.max_deleted_id)])
        self._view.show_summary(rows)
        if s.note:                                                                      # type: ignore[attr-defined]
            self._view.set_notice(f"Some details are not allowed: {s.note}")            # type: ignore[attr-defined]

    # ---- groups and consumers ---------------------------------------------------------
    def _load_groups(self) -> None:
        key = self._key
        self._ask("groups", lambda: self._session.stream_groups(key), self._on_groups)

    def _on_groups(self, groups: object) -> None:
        rows: list[st.Group] = list(groups)                                             # type: ignore[call-overload]
        self._group_rows = rows[:MAX_GROUP_ROWS]
        note = "No consumer groups" if not rows else \
            f"Showing {MAX_GROUP_ROWS:,} of {len(rows):,} groups" if len(rows) > MAX_GROUP_ROWS else ""
        self._view.show_groups([[_cell(g.name), _number(g.consumers), _number(g.pending),
                                 "—" if g.last_delivered is None else str(g.last_delivered),
                                 "unknown" if g.lag is None else f"{g.lag:,}"] for g in self._group_rows], note)

    def on_group_activated(self, row: int) -> None:
        if not 0 <= row < len(self._group_rows):
            return
        self._group = self._group_rows[row].name
        self._group_tab = "consumers"
        self._pending_consumer, self._pending_idle = None, ""
        self._pending_starts = [None]
        self._pending_page = st.PendingPage((), None)
        self._view.set_notice("")
        self._view.show_group(_cell(self._group))
        self._view.set_group_tab("consumers")
        self._view.show_consumers([], "Reading…")
        self._view.show_pending([], "", False, False)
        self._show_entry("pending", None)
        self._load_group()

    def on_back(self) -> None:
        for area in ("consumers", "pending_summary", "pending", "pending_entry"):
            self._tokens[area] = self._tokens.get(area, 0) + 1
        self._group = None
        self._marked = []
        self._update_actions()
        self._view.show_group("")
        self._load_groups()

    def on_group_tab(self, name: str) -> None:
        if self._group is None:
            return
        self._group_tab = name
        self._update_actions()
        self._view.set_group_tab(name)
        self._view.set_notice("")
        self._load_group()

    def _load_group(self) -> None:
        key, group = self._key, self._group
        if self._group_tab == "consumers":
            self._ask("consumers", lambda: self._session.stream_consumers(key, group), self._on_consumers)
        else:
            self._ask("pending_summary", lambda: self._session.stream_pending_summary(key, group),
                      self._on_pending_summary)
            self._load_pending()

    def _on_consumers(self, consumers: object) -> None:
        rows: list[st.Consumer] = list(consumers)                                       # type: ignore[call-overload]
        self._consumer_rows = rows[:MAX_GROUP_ROWS]
        note = "No consumers" if not rows else \
            f"Showing {MAX_GROUP_ROWS:,} of {len(rows):,} consumers" if len(rows) > MAX_GROUP_ROWS else ""
        self._view.show_consumers([[_cell(c.name), _number(c.pending), duration(c.idle_ms), duration(c.inactive_ms)]
                                   for c in self._consumer_rows], note)

    def on_consumer_activated(self, row: int) -> None:
        if 0 <= row < len(self._consumer_rows):
            self._pending_consumer = self._consumer_rows[row].name
            self._pending_starts = [None]
            self.on_group_tab("pending")

    # ---- pending entries --------------------------------------------------------------
    def _idle_supported(self) -> bool:
        info = getattr(self._session, "info", None)
        if info is None or info.product != "Redis":
            return True
        try:
            major, minor = (int(p) for p in info.version.split(".")[:2])
        except ValueError:
            return True
        return (major, minor) >= (6, 2)

    def _on_pending_summary(self, s: object) -> None:
        summary: st.PendingSummary = s                                                  # type: ignore[assignment]
        self._pending_total = summary.count
        self._pending_names = [name for name, _ in summary.consumers]
        if self._pending_consumer is not None and self._pending_consumer not in self._pending_names:
            self._pending_names.append(self._pending_consumer)          # nothing pending, still the chosen one
        labels = ["All consumers"] + [_cell(n) for n in self._pending_names]
        selected = 0 if self._pending_consumer is None else self._pending_names.index(self._pending_consumer) + 1
        span = f"   IDs {summary.first_id} … {summary.last_id}" if summary.count else ""
        supported = self._idle_supported()
        self._view.set_pending_filters(
            f"{summary.count:,} pending{span}", labels, selected, self._pending_idle, supported,
            "Only entries idle at least this many seconds. The server scans the whole pending list."
            if supported else "Needs Redis 6.2 or newer")

    def on_pending_apply(self, consumer_index: int, idle: str) -> None:
        text = idle.strip()
        if text and not text.isdigit():
            self._view.set_notice("Idle time is a whole number of seconds")
            return
        self._pending_consumer = (self._pending_names[consumer_index - 1]
                                  if 0 < consumer_index <= len(self._pending_names) else None)
        self._pending_idle = text
        self._pending_starts = [None]
        self._view.set_notice("")
        self._load_pending()

    def _load_pending(self) -> None:
        key, group, start = self._key, self._group, self._pending_starts[-1]
        consumer = self._pending_consumer
        idle_ms = int(self._pending_idle or 0) * 1000 if self._idle_supported() else 0
        self._ask("pending", lambda: self._session.stream_pending(key, group, start, consumer, idle_ms),
                  self._on_pending)

    def _on_pending(self, page: object) -> None:
        self._pending_page = page                                                       # type: ignore[assignment]
        self._render_pending()
        self._show_entry("pending", None, "Select a pending entry to read it")

    def _render_pending(self) -> None:
        rows = self._pending_page.rows
        self._marked = []                       # the table is refilled: nothing stays selected
        self._update_actions()
        first = len(self._pending_starts) == 1
        left = f"{len(rows):,} shown · page {len(self._pending_starts)}" if rows else "No pending entries"
        self._view.show_pending([[r.id.utc_text() if self._dates else str(r.id), _cell(r.consumer),
                                  duration(r.idle_ms), f"{r.deliveries:,}"] for r in rows],
                                left, not first, self._pending_page.next_start is not None)

    def on_pending_next(self) -> None:
        if self._pending_page.next_start is not None:
            self._pending_starts.append(self._pending_page.next_start)
            self._load_pending()

    def on_pending_prev(self) -> None:
        if len(self._pending_starts) > 1:
            self._pending_starts.pop()
            self._load_pending()

    def on_pending_selected(self, row: int) -> None:
        if 0 <= row < len(self._pending_page.rows):
            key, sid = self._key, self._pending_page.rows[row].id
            self._ask("pending_entry", lambda: self._session.stream_entry(key, sid),
                      lambda e: self._show_entry("pending", e,
                                                 "" if e else "Entry deleted from the stream, still pending"))
