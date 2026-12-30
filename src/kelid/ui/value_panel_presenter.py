"""Presenter for the value panel (the selected key's value). Never touches widgets.

Reads are fetched in bounded pieces (string chunks, collection pages) and cached as bytes; the view
mode, encoding and invisible-character toggles are local re-renders of the cache (no I/O).
Every async result carries the selection generation and is dropped when it is stale.
"""
from __future__ import annotations

import hashlib
import time
from typing import Callable, Protocol

from kelid.ui.edit_targets import EditRequest
from kelid.ui.stream_presenter import StreamPresenter
from kelid.domain.decoders import BIDI_CONTROLS, REGISTRY, DecodeOptions, DecodeResult, escape_bytes, escape_name, is_binary, reveal_bidi, reveal_invisible
from kelid.domain.format import age_text, describe_ttl, full_time, human_size, show_bytes
from kelid.domain.jsonview import MAX_JSON_BYTES, format_json, reindent
from kelid.domain.paging import MAX_CACHED_ROWS, PAGE_ROWS, Deduper, filter_rows
from kelid.services.connection_tester import classify_error
from kelid.services.session import CHUNK, MAX_STRING_VIEW, Session

Watch = Callable[[object, Callable[[object], None]], None]
STRING_MODES = ["raw", "text", "hex", "json"]
COLUMNS = {"hash": ["field", "value"], "list": ["index", "value"], "set": ["member"], "zset": ["member", "score"]}
HEX_VIEW_BYTES = 1 << 20      # the hex view shows the first MiB (it is windowed by rows)


class ValuePanelView(Protocol):
    def show_hint(self) -> None: ...
    def show_loading(self, title: str) -> None: ...
    def show_message(self, title: str, text: str, retry: bool) -> None: ...
    def show_header(self, name: str, typ: str, meta: str) -> None: ...
    def set_controls(self, modes: list[str], mode: str, encoding: str, invisible: bool, copyable: bool) -> None: ...
    def show_text(self, text: str, flags: list[str]) -> None: ...
    def show_table(self, columns: list[str], rows: list[list[str]], append: bool) -> None: ...
    def set_footer(self, left: str, badges: list[str], more_label: str) -> None: ...  # "" hides the button
    def set_banner(self, text: str) -> None: ...
    def set_json_options(self, visible: bool, minify: bool) -> None: ...
    def set_pager(self, can_prev: bool) -> None: ...                 # the "Previous" button
    def set_filter_visible(self, visible: bool) -> None: ...
    def set_filter_text(self, text: str) -> None: ...
    def set_clipboard(self, text: str) -> None: ...
    def set_reload_enabled(self, enabled: bool) -> None: ...
    def set_freshness(self, text: str, stale: bool, tip: str) -> None: ...      # "Read 14:02:15 · unchanged"
    def set_edit_state(self, visible: bool, enabled: bool, tip: str) -> None: ...   # the Edit button
    def set_collection_actions(self, visible: bool, can_add: bool, can_delete: bool, tip: str, noun: str = "field") -> None: ...  # Add / Delete field


MAX_EDIT_CELL = 16 * 1024 * 1024


def _major(version: str) -> int:
    try:
        return int(str(version).split(".")[0])
    except ValueError:
        return 99


def _has_bidi(cell: bytes) -> bool:
    return any(ord(c) in BIDI_CONTROLS for c in cell.decode("utf-8", "ignore"))


class ValuePanelPresenter:
    def __init__(self, view: ValuePanelView, session: Session, watch: Watch,
                 clock: Callable[[], float] = time.time):
        self._clock = clock
        self._available = True            # False while the connection is down
        self._view = view
        self._session = session
        self._watch = watch
        self._gen = 0
        self._closed = False
        self._writable = False            # the session may write (write mode on)
        self._edit_host = None            # edit_host(EditRequest): opens the editor / delete flow
        self._stream = None
        self._page_rows, self._auto_json, self._decode_escapes = PAGE_ROWS, False, True
        stream_view = getattr(view, "stream_view", None)
        if hasattr(stream_view, "set_presenter"):
            self._stream = StreamPresenter(stream_view, session, watch)
            stream_view.set_presenter(self._stream)
            self._stream.set_edit_host(lambda request: self._edit_host and self._edit_host(request))
        self._reset()

    def _reset(self) -> None:
        self._key = b""
        self._typ = ""
        self._size = 0
        self._ttl = -1
        self._data = b""              # string bytes loaded so far
        self._rows: list[list[bytes]] = []
        self._shown_idx: list[int] = []        # _rows index of each table row on screen
        self._sel: int | None = None           # selected _rows index (hash field edit / delete)
        self._cursor: int | None = None
        self._seen = Deduper()
        self._total: int | None = None
        self._mode = "text"
        self._encoding = "utf-8"
        self._invisible = False
        self._loading = False
        self._retyped = False
        self._shown = False
        self._minify = False
        self._json: tuple | None = None        # ((len(data), minify), JsonResult)
        self._page_idx = 0
        self._last_shown = 0                   # the furthest page that has been on screen
        self._filter = ""
        self._busy = False                     # a read of this key is in flight
        self._read_at: float | None = None     # when the head and first chunk/page were read
        self._fp: tuple | None = None          # what that read contained (to say "changed"/"unchanged")
        self._changed = ""
        self._reloading = False
        self._keep: dict | None = None         # settings carried over a reload
        self._keep_stream = False
        self._prev_state: dict | None = None   # the shown state, put back if the reload fails
        self._prev_fp: tuple | None = None

    # ---- called by the browser presenter ---------------------------------------
    def open(self, key: bytes, _retyped: bool = False) -> None:
        self._gen += 1
        self._reset()
        self._reset_stream()
        self._key = key
        self._retyped = _retyped
        self._view.set_filter_text("")
        self._busy = True
        self._view.set_reload_enabled(False)
        self._view.set_freshness("", False, "")
        self._view.show_loading(escape_name(key))
        gen = self._gen
        self._watch(self._session.open_value(key), lambda r: self._on_head(r, gen))

    def current_key(self) -> bytes | None:
        return self._key or None

    # ---- reload (T3.x): read the open key again, keep the view settings --------------
    def reload(self) -> None:
        if not self._key or self._busy or not self._available or self._closed:
            return
        was_stream = self._typ == "stream"
        keep = dict(typ=self._typ, mode=self._mode, enc=self._encoding, inv=self._invisible, mini=self._minify,
                    filter=self._filter)
        prev = {k: v for k, v in self.__dict__.items()
                if k not in ("_view", "_session", "_watch", "_clock", "_gen", "_closed", "_available",
                             "_writable", "_edit_host", "_stream", "_page_rows", "_auto_json", "_decode_escapes")}
        prev_fp, key, was_shown = self._fp, self._key, self._shown
        self._gen += 1
        self._reset()
        self._key, self._keep = key, keep
        self._keep_stream = was_stream
        self._prev_state = prev if was_shown else None
        self._prev_fp = prev_fp
        self._reloading = True
        self._encoding, self._invisible, self._minify, self._filter = keep["enc"], keep["inv"], keep["mini"], keep["filter"]
        self._busy = True
        self._view.set_reload_enabled(False)
        self._view.set_freshness("Reading…", False, "")
        gen = self._gen
        self._watch(self._session.open_value(key), lambda r: self._on_head(r, gen))

    def set_available(self, available: bool) -> None:
        self._available = available
        if self._stream is not None:
            self._stream.set_available(available)
        self._view.set_reload_enabled(available and bool(self._key) and not self._busy)
        self._update_edit()

    # ---- editing (R2-B): the browser presenter says when writing is on ------------------------
    def set_writable(self, writable: bool) -> None:
        self._writable = writable
        self._update_edit()

    def set_options(self, rows_per_page: int, json_view: bool, decode_escapes: bool) -> None:
        """The reading settings. A change that alters what is on screen reads or renders the open value again."""
        paged = rows_per_page != self._page_rows
        shown = decode_escapes != self._decode_escapes
        self._page_rows, self._auto_json, self._decode_escapes = rows_per_page, json_view, decode_escapes
        self._json = None
        if not self._shown:
            return
        if paged and self._typ in COLUMNS:
            self.reload()
        elif shown and self._typ == "string" and self._mode == "json":
            self._render_string()

    def _looks_like_json(self) -> bool:
        data = self._data
        return (len(data) == self._size and len(data) <= MAX_JSON_BYTES and data.lstrip()[:1] in (b"{", b"[")
                and format_json(data, complete=True).ok)

    def set_edit_host(self, host) -> None:
        self._edit_host = host

    def _edit_blocker(self) -> str:
        """'' when the open value (or the selected hash field) can be edited, else why not (the button tooltip)."""
        if not self._writable:
            return "Turn writing on to edit"
        if not self._available:
            return "Not connected"
        if self._typ == "set":
            return "Set members cannot be edited; add or delete a member instead"
        if self._typ not in ("string", "hash", "zset", "list") or not self._shown:
            return "Only string, hash, set and sorted-set values can be edited in this version"
        if self._busy or self._loading:
            return "Reading the value…"
        if self._typ == "list" and self._total is None:
            return "Reading the value…"
        if self._typ in ("hash", "zset", "list"):
            if self._sel is None:
                return "Select a row to edit it"
            if any(len(c) > MAX_EDIT_CELL for c in self._rows[self._sel]):
                return "This field is too large to edit here"
            return ""
        if len(self._data) != self._size:
            return f"Only {len(self._data):,} of {self._size:,} bytes are loaded; editing needs the whole value"
        info = getattr(self._session, "info", None)
        if info is not None and info.product == "Redis" and _major(info.version) < 6:
            return "This server is older than Redis 6.0 and cannot keep the TTL on save"
        return ""

    def _update_edit(self) -> None:
        reason = self._edit_blocker()
        can = self._writable and self._available and self._shown and not self._busy and not self._loading
        self._view.set_edit_state(self._writable and self._typ in ("string", "hash", "zset", "list"), not reason, reason)
        coll = self._writable and self._typ in ("hash", "set", "zset", "list")
        self._view.set_collection_actions(coll, coll and can, coll and can and self._sel is not None,
                                          "" if can else "Turn writing on and wait for the data to load",
                                          "field" if self._typ == "hash" else "element" if self._typ == "list" else "member")

    def on_row_selected(self, display_row: int | None) -> None:
        self._sel = (self._shown_idx[display_row] if display_row is not None and 0 <= display_row < len(self._shown_idx)
                     else None)
        self._update_edit()

    def on_edit(self) -> None:
        if self._edit_blocker() or self._edit_host is None:
            return
        if self._typ == "hash":
            f, v = self._rows[self._sel]
            self._edit_host(EditRequest("hash_field", self._key, bytes(f), bytes(v)))
        elif self._typ == "list":
            i, v = self._rows[self._sel]
            self._edit_host(EditRequest("list_edit", self._key, bytes(i), bytes(v), self._total))
        elif self._typ == "zset":
            m, sc = self._rows[self._sel]
            self._edit_host(EditRequest("zset_score", self._key, bytes(m), bytes(sc)))
        else:
            self._edit_host(EditRequest("string", self._key, None, bytes(self._data)))

    def on_add_field(self) -> None:
        kind = {"hash": "hash_add", "set": "set_add", "zset": "zset_add", "list": "list_add"}.get(self._typ)
        if self._writable and self._available and kind and self._edit_host is not None:
            if kind == "list_add":              # the selected row, if any, is the anchor for before / after
                row = self._rows[self._sel] if self._sel is not None and self._total is not None else None
                self._edit_host(EditRequest(kind, self._key, bytes(row[0]) if row else None,
                                            bytes(row[1]) if row else None, self._total))
            else:
                self._edit_host(EditRequest(kind, self._key))

    def on_delete_field(self) -> None:
        kind = {"hash": "hash_delete", "set": "set_delete", "zset": "zset_delete", "list": "list_delete"}.get(self._typ)
        if self._writable and self._available and kind and self._sel is not None and self._edit_host \
                and (self._typ != "list" or self._total is not None):
            row = self._rows[self._sel]
            loaded = bytes(row[1]) if len(row) > 1 else None
            self._edit_host(EditRequest(kind, self._key, bytes(row[0]), loaded, self._total))

    def refresh_age(self) -> None:
        if self._shown and not self._busy:
            self._update_freshness()

    def _update_freshness(self) -> None:
        if self._read_at is None:
            self._view.set_freshness("", False, "")
            return
        text, stale = age_text("Read", "Read", self._read_at, self._clock(), 300)
        if self._changed:
            text += f" · {self._changed}"
        self._view.set_freshness(text, stale, f"Read from the server {full_time(self._read_at)}")

    def _fingerprint(self) -> tuple:
        if self._typ == "string":
            return ("s", self._size, hashlib.blake2b(self._data, digest_size=8).digest())
        digest = hashlib.blake2b(repr(sorted(self._rows)).encode(), digest_size=8).digest() if self._cursor is None else None
        return ("c", self._typ, self._total, digest)

    def _settle(self) -> None:
        """The first data of an open/reload is on screen."""
        self._busy = False
        self._read_at = self._clock()
        fp = self._fingerprint()
        self._changed = "" if not self._reloading or self._prev_fp is None else (
            "unchanged" if fp == self._prev_fp else "changed")
        self._fp = fp
        self._reloading, self._keep, self._prev_state = False, None, None
        self._view.set_reload_enabled(self._available)
        self._update_freshness()
        self._update_edit()

    def _idle(self) -> None:
        """A read ended without data (error, missing key): reload stays available as a retry."""
        self._busy = False
        self._view.set_reload_enabled(self._available and bool(self._key))
        self._view.set_freshness("", False, "")

    def _reset_stream(self) -> None:
        if self._stream is not None:
            self._stream.reset()

    def unavailable(self) -> None:
        self._reset_stream()
        self._gen += 1
        self._busy = False
        self._view.show_message("Not available while disconnected", "This value can be read after Kelid reconnects.", False)

    def clear(self) -> None:
        self._gen += 1
        self._reset()
        self._reset_stream()
        self._view.set_reload_enabled(False)
        self._view.set_freshness("", False, "")
        self._view.set_filter_text("")
        self._view.show_hint()

    def close(self) -> None:
        self._closed = True
        self._gen += 1
        self._reset()
        self._reset_stream()

    # ---- events from the view --------------------------------------------------
    def on_mode_changed(self, mode: str) -> None:
        if self._shown and self._typ == "string" and mode in STRING_MODES:
            self._mode = mode
            self._render_string()

    def on_encoding_changed(self, encoding: str) -> None:
        if self._shown and self._typ == "string":
            self._encoding = encoding
            if self._mode == "raw":
                self._mode = "text"
            self._render_string()

    def on_invisible_toggled(self, on: bool) -> None:
        if not self._shown:
            return
        self._invisible = on
        if self._typ == "string":
            self._render_string()
        elif self._typ in COLUMNS:
            self._render_table()

    def on_minify_toggled(self, on: bool) -> None:
        if self._shown and self._typ == "string":
            self._minify = on
            self._render_string()

    def on_filter_changed(self, text: str) -> None:
        if self._shown and self._typ in COLUMNS and text != self._filter:
            self._filter = text
            self._render_table()

    def on_prev_page(self) -> None:
        if self._shown and self._typ != "string" and not self._filter and self._page_idx > 0:
            self._page_idx -= 1
            self._render_table()

    def _next_page_loaded(self) -> bool:
        """The next page can be shown without a read: it was shown before, it is whole, or nothing more is coming."""
        start = (self._page_idx + 1) * self._page_rows
        more = self._cursor is not None and len(self._rows) < MAX_CACHED_ROWS
        return start < len(self._rows) and (self._page_idx < self._last_shown
                                             or start + self._page_rows <= len(self._rows) or not more)

    def on_load_more(self) -> None:
        if not self._shown or self._loading:
            return
        if self._typ != "string" and not self._filter and self._next_page_loaded():
            self._page_idx += 1                     # the next page is already loaded: no I/O
            self._render_table()
            return
        gen = self._gen
        if self._typ == "string":
            if len(self._data) >= min(self._size, MAX_STRING_VIEW):
                return
            self._loading = True
            n = min(CHUNK, self._size - len(self._data), MAX_STRING_VIEW - len(self._data))
            self._watch(self._session.get_range(self._key, len(self._data), n), lambda r: self._on_chunk(r, gen))
        elif self._cursor is not None and len(self._rows) < MAX_CACHED_ROWS:
            self._request_page(self._cursor)

    def on_reload(self) -> None:
        self.reload()

    def on_retry(self) -> None:
        if self._key:
            self.open(self._key)

    def on_copy(self, fmt: str) -> None:
        """fmt: raw | hex | escaped | key. Copies what is loaded; no I/O."""
        if fmt == "key":
            self._view.set_clipboard(show_bytes(self._key))
            return
        if not self._shown:
            return
        data = self._data if self._typ == "string" else b"\n".join(b"\t".join(r) for r in self._rows)
        if fmt == "hex":
            self._view.set_clipboard(data.hex(" "))
        elif fmt == "escaped":
            self._view.set_clipboard(escape_bytes(data))
        else:
            try:
                self._view.set_clipboard(data.decode("utf-8"))
            except UnicodeDecodeError:                     # the clipboard carries text: fall back to escapes
                self._view.set_clipboard(escape_bytes(data))

    # ---- results -----------------------------------------------------------------
    def _name(self) -> str:
        return escape_name(self._key)

    def _on_head(self, result: object, gen: int) -> None:
        if gen != self._gen or self._closed:
            return
        if isinstance(result, BaseException):
            self._error(result)
            return
        h = result
        self._typ, self._size, self._ttl = h.type, h.size, h.ttl      # type: ignore[attr-defined]
        if self._keep and self._keep["typ"] != h.type:                # type: ignore[attr-defined]
            self._filter = ""                                         # a different kind of value: start fresh
            self._view.set_filter_text("")
        if h.type == "none":                                          # type: ignore[attr-defined]
            self._reloading, self._keep, self._prev_state = False, None, None
            self._idle()
            self._view.show_message("This key no longer exists",
                                    "It was deleted or expired since the list was scanned. Refresh the list (F5).", False)
            return
        if h.type == "stream" and self._stream is not None:          # type: ignore[attr-defined]
            self._open_stream()
            return
        if h.type in ("other", "stream"):                             # type: ignore[attr-defined]
            self._idle()
            name = h.raw_type or h.type                               # type: ignore[attr-defined]
            self._view.show_message("This key type can't be shown yet", f"Type “{name}” is not supported in this version.", False)
            return
        self._loading = True
        if h.type == "string":                                        # type: ignore[attr-defined]
            n = min(CHUNK, self._size, MAX_STRING_VIEW)
            if n == 0:
                self._loading = False
                self._open_string()
                return
            self._watch(self._session.get_range(self._key, 0, n), lambda r: self._on_chunk(r, gen))
        else:
            self._request_page(0)

    def _open_stream(self) -> None:
        """The stream viewer reads and renders; this panel keeps the header, Reload and freshness."""
        reloading = self._reloading
        self._shown = True
        self._prev_fp = None                      # a length alone cannot say "unchanged"
        count = "length not allowed" if self._size < 0 else f"{self._size:,} entries"
        self._view.show_header(self._name(), self._typ, f"{describe_ttl(self._ttl)}  ·  {count}")
        self._view.show_stream()                  # type: ignore[attr-defined]
        self._settle()
        if reloading and self._keep_stream:
            self._stream.reload()                 # type: ignore[union-attr]
        else:
            self._stream.open(self._key)          # type: ignore[union-attr]

    def _on_chunk(self, result: object, gen: int) -> None:
        if gen != self._gen or self._closed:
            return
        self._loading = False
        if isinstance(result, BaseException):
            self._error(result)
            return
        first = not self._shown
        self._data += bytes(result)                                   # type: ignore[arg-type]
        if first:
            self._open_string()
        else:
            self._render_string()

    def _open_string(self) -> None:
        self._shown = True
        k = self._keep
        if k and k["typ"] == "string":
            self._mode = k["mode"]
        elif is_binary(self._data[:65536]):
            self._mode = "hex"
        else:
            self._mode = "json" if self._auto_json and self._looks_like_json() else "text"
        self._settle()
        self._render_string()

    def _request_page(self, cursor: int) -> None:
        self._loading = True
        gen = self._gen
        self._watch(self._session.read_page(self._key, self._typ, cursor, self._page_rows, self._seen),
                    lambda r: self._on_page(r, gen))

    def _on_page(self, result: object, gen: int) -> None:
        if gen != self._gen or self._closed:
            return
        self._loading = False
        if isinstance(result, BaseException):
            if "WRONGTYPE" in str(result) and not self._retyped:      # the type changed since the scan
                self.open(self._key, _retyped=True)
                return
            self._error(result)
            return
        first = not self._shown
        self._shown = True
        page = result
        full = (self._page_idx + 1) * self._page_rows <= len(self._rows)     # the page on screen had every row
        self._rows += page.rows                                       # type: ignore[attr-defined]
        if not first and full and page.rows:                          # type: ignore[attr-defined]
            self._page_idx += 1
        self._cursor, self._total = page.next_cursor, page.total      # type: ignore[attr-defined]
        if first:
            self._settle()
        self._render_table()

    def _error(self, exc: BaseException) -> None:
        label, message = classify_error(exc)
        text = str(exc)
        prev = self._prev_state if self._reloading else None
        self._reloading, self._keep = False, None
        if prev is not None:                       # a failed reload: the old value stays, with a note
            self.__dict__.update(prev)
            self._prev_state = None
            self._busy = False
            self._view.set_reload_enabled(self._available)
            self._update_freshness()
            self._view.set_banner(f"Reload failed ({label}): {message}. Showing the data read at "
                                  f"{full_time(self._read_at or self._clock())[11:]}.")
            return
        self._idle()
        if "NOPERM" in text:
            self._view.show_message("Not allowed", text, False)
        else:
            self._view.show_message("Could not read the value", f"{label}: {message}", True)

    # ---- rendering (local; no I/O) -------------------------------------------------
    def _header(self) -> None:
        size = human_size(self._size) if self._typ == "string" else f"{self._size:,} items"
        self._view.show_header(self._name(), self._typ, f"{describe_ttl(self._ttl)}  ·  {size}")

    def _render_string(self) -> None:
        self._header()
        data = self._data
        loaded, cap = len(data), min(self._size, MAX_STRING_VIEW)
        partial = self._size > loaded
        banner = (f"Showing the first {human_size(loaded)} of {human_size(self._size)}. Copy works on the loaded part only."
                  if partial else "")
        jbadges: list[str] = []
        jnote = ""
        jflags: list[str] = []
        if self._mode == "json":
            res, banner, jbadges, jnote, jflags = self._render_json(data, partial, banner)
        elif self._mode == "hex":
            from kelid.domain.decoders import HexDecoder
            res = HexDecoder().decode(data[:HEX_VIEW_BYTES], DecodeOptions(hex_rows=HEX_VIEW_BYTES // 16))
        else:
            res = REGISTRY[self._mode].decode(
                data, DecodeOptions(encoding=self._encoding, show_invisible=self._invisible))
        self._view.set_controls(STRING_MODES, self._mode, self._encoding, self._invisible, True)
        self._view.set_json_options(self._mode == "json", self._minify)
        self._view.set_filter_visible(False)
        self._view.set_pager(False)
        self._view.show_text(res.text, sorted(res.flags) + jflags)
        badges = list(jbadges)
        if is_binary(data[:65536]):
            badges.append("Binary")
        if not res.ok and self._mode not in ("hex", "json"):
            badges.append("Invalid bytes shown as \\xNN")
        if "bidi-controls" in res.flags:
            badges.append("Bidi control characters")
        self._view.set_banner(banner)
        left = jnote or res.note or (f"{loaded:,} bytes" if not partial else f"{loaded:,} of {self._size:,} bytes")
        more = ""
        if loaded < cap:
            more = f"Load next {human_size(min(CHUNK, cap - loaded))}"
        elif partial:
            left += f"  ·  limit {human_size(MAX_STRING_VIEW)}"
        self._view.set_footer(left, badges, more)

    def _render_json(self, data: bytes, partial: bool, banner: str):
        """Returns (DecodeResult-like, banner, badges, footer note, view flags). No I/O."""
        key = (len(data), self._minify, partial)
        if self._json is None or self._json[0] != key:
            self._json = (key, format_json(data, complete=not partial, minify=self._minify))
        r = self._json[1]
        n = r.notes
        if r.ok:
            shown = r.text
            if not self._decode_escapes:          # the stored tokens, only laid out again
                source = data.removeprefix(b"\xef\xbb\xbf").decode("utf-8")
                shown = reindent(source, minify=self._minify)[:len(r.text) if r.truncated else None]
            text = reveal_invisible(shown) if self._invisible else shown
            badges = ["Valid JSON"] + (["Duplicate keys shown as stored"] if "duplicate-keys" in n else [])
            note = f"Valid JSON · {r.summary}" + ("  ·  output cut at 2M characters" if r.truncated else "")
            return DecodeResult(text, True, "", frozenset()), banner, badges, note, ["json"]
        # not shown as JSON: fall back to the original text, never hide the value
        fb = REGISTRY["text"].decode(data, DecodeOptions(encoding="utf-8", show_invisible=self._invisible))
        if r.partial:
            msg = "JSON can't be checked until the whole value is loaded."
            return fb, f"{banner} {msg}".strip(), ["Partial"], "", []
        if "empty" in n:
            return fb, "", ["Empty value"], "Empty value · not valid JSON", []
        if "too-large" in n:
            return fb, f"Too large to format here (over {human_size(MAX_JSON_BYTES)}). Use Raw or Text.", [], "", []
        e = r.error
        if "bad-utf8" in n:
            why = f"Not valid UTF-8 (first bad byte at offset {e.offset:,}), so it can't be read as JSON."  # type: ignore[union-attr]
        elif "depth" in n:
            why = f"Not shown as JSON: {e.msg}."                                                      # type: ignore[union-attr]
        else:
            why = f"Not valid JSON: {e.msg} at line {e.line}, column {e.col}."                         # type: ignore[union-attr]
        return fb, f"{why} Showing the original text.", ["Invalid JSON"], "", []

    def _render_table(self) -> None:
        self._header()
        self._view.set_controls(["table"], "table", self._encoding, self._invisible, True)
        self._view.set_json_options(False, False)
        self._view.set_banner("")
        total = self._total if self._total is not None else len(self._rows)
        capped = len(self._rows) >= MAX_CACHED_ROWS and self._cursor is not None
        more_cursor = self._cursor is not None and not capped
        badges = ["Order not guaranteed"] if self._typ in ("hash", "set") and self._cursor is not None else []
        if capped:
            badges.append(f"Row cache limit {MAX_CACHED_ROWS:,} reached")
        self._view.set_filter_visible(bool(self._rows) or bool(self._filter))
        if any(c and _has_bidi(c) for r in self._rows for c in r):
            badges.append("Bidi control characters shown")
        if self._filter:                                       # filter covers every loaded row, no paging
            idx = filter_rows(self._rows, self._filter)
            self._shown_idx, self._sel = list(idx), None
            self._view.show_table(COLUMNS[self._typ], [[self._cell(c) for c in self._rows[i]] for i in idx], False)
            self._view.set_pager(False)
            left = (f"{len(idx):,} matches in {len(self._rows):,} loaded rows" if idx
                    else f"No loaded rows match “{self._filter}”")
            badges.append("Filter covers loaded rows only")
            self._view.set_footer(left, badges, f"Load {self._page_rows} more" if more_cursor else "")
            return
        self._last_shown = max(self._last_shown, self._page_idx)
        lo = self._page_idx * self._page_rows          # the app cuts the pages: a small hash or set arrives whole
        hi = min(lo + self._page_rows, len(self._rows))
        self._shown_idx, self._sel = list(range(lo, hi)), None
        self._view.show_table(COLUMNS[self._typ], [[self._cell(c) for c in r] for r in self._rows[lo:hi]], False)
        self._view.set_pager(self._page_idx > 0)
        self._update_edit()
        left = f"Rows {lo + 1:,}–{hi:,} of {total:,}" if hi > lo else "0 items"
        has_next = hi < len(self._rows) or more_cursor
        self._view.set_footer(left, badges, f"Next {self._page_rows}" if has_next else "")

    def _cell(self, b: bytes) -> str:
        t = reveal_bidi(escape_bytes(b))
        return reveal_invisible(t) if self._invisible else t
