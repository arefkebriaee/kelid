"""Presenter for a server's key browser window. Never touches widgets: only calls view methods."""
from __future__ import annotations

import time
from typing import Callable, Protocol

from kelid.domain.profile import ConnectionProfile
from kelid.services.connection_tester import classify_error
from kelid.services.reconnect import ConnectionLost, ConnState, ConnStatus, Scheduler
from kelid.domain.decoders import escape_name
from kelid.domain.format import describe_ttl
from kelid.services.session import ScanPage, Session, SessionInfo
from kelid.ui.command_log_presenter import CommandLogPresenter
from kelid.ui.value_panel_presenter import ValuePanelPresenter

PAGE_COUNT = 1000
MAX_KEYS = 1_000_000


class BrowserView(Protocol):
    def set_identity(self, name: str, env: str, color: str, address: str, tls_unverified: bool) -> None: ...
    def set_connection_state(self, state: str, text: str) -> None: ...  # connecting|connected|failed
    def show_connect_error(self, headline: str, detail: str) -> None: ...
    def set_server_info(self, text: str) -> None: ...
    def set_controls(self, can_scan: bool, can_stop: bool) -> None: ...
    def show_empty(self, text: str, clear_kind: str) -> None: ...  # clear_kind: "" | "pattern" | "types"
    def show_tree(self) -> None: ...
    def set_sort_mode(self, mode: str) -> None: ...  # alpha | type
    def set_type_filters(self, active: list[str], counts: dict[str, int], visible: bool) -> None: ...
    def apply_view(self, sort: str, types: list[str], order: bool) -> bool: ...  # True if sorted
    def type_counts(self) -> dict[str, int]: ...
    def shown_count(self) -> int: ...
    def set_pattern(self, text: str) -> None: ...
    def reset_keys(self) -> None: ...
    def add_keys(self, keys: list[bytes], types: list[str], ttls: list[int]) -> None: ...
    def finish_keys(self, sort: str, types: list[str]) -> bool: ...  # True if the view sorted them
    def show_progress(self, loaded: int, dbsize: int | None, scanning: bool, note: str) -> None: ...
    def show_scan_error(self, text: str) -> None: ...
    def show_selected(self, text: str) -> None: ...
    def set_reconnect_banner(self, text: str, kind: str, can_retry: bool, can_stop: bool) -> None: ...  # kind: ""|warn|error|ok
    def set_stale(self, stale: bool, since: str = "") -> None: ...   # since: "Stale · 14:03:12" while the data is old
    def select_key(self, key: bytes) -> tuple[str, int] | None: ...  # highlight a loaded key; (type, ttl) or None


class BrowserEvents(Protocol):
    """Told about this server's connection and database list (the main window's sidebar)."""
    def on_state(self, profile_id: str, state: str, text: str) -> None: ...  # connecting|connected|failed
    def on_databases(self, profile_id: str, databases: list[tuple[int, int]], current: int) -> None: ...  # (db, keys)


class _NoEvents:
    def on_state(self, profile_id, state, text): pass
    def on_databases(self, profile_id, databases, current): pass


Watch = Callable[[object, Callable[[object], None]], None]


class BrowserPresenter:
    def __init__(self, view: BrowserView, session: Session, watch: Watch, profile: ConnectionProfile,
                 events: BrowserEvents | None = None, value: ValuePanelPresenter | None = None,
                 log: CommandLogPresenter | None = None, scheduler: Scheduler | None = None):
        self._view = view
        self._log = log
        self._scheduler = scheduler
        self._lost = False             # the connection dropped after it had been up (reconnect flow)
        self._tick_token = 0
        self._resume_key: bytes | None = None
        self._reselect: bytes | None = None   # key to highlight again once the rescan after a reconnect ends
        if hasattr(session, "subscribe_state"):
            session.subscribe_state(self._state_from_worker)
        self._value = value or ValuePanelPresenter(view.value_panel, session, watch)  # type: ignore[attr-defined]
        self._events: BrowserEvents = events or _NoEvents()
        self._session = session
        self._watch = watch
        self._profile = profile
        self._pattern = ""
        self._gen = 0          # bumps on every scan start/stop/db switch: stale results are dropped
        self._scanning = False
        self._connected = False
        self._loaded = 0
        self._dbsize: int | None = None
        self._closed = False
        self._sort = "alpha"   # alpha | type: kept across rescans and database switches
        self._types: set[str] = set()   # active type filters (empty = every type); reset per connection/database
        self._empty_kind = ""

    # ---- events from the view -------------------------------------------------
    def on_opened(self) -> None:
        p = self._profile
        self._view.set_identity(p.name, p.env, p.effective_color(), f"{p.host}:{p.port}", p.tls and p.tls_skip_verify)
        if self._log:
            self._log.on_opened()
        self._connect()

    def on_retry_clicked(self) -> None:
        if not self._connected and not self._closed:
            self._connect()

    def on_scan_clicked(self, pattern: str) -> None:
        if not self._connected:
            return
        self._reselect = None
        self._pattern = pattern.strip()
        self._start_scan()

    def on_clear_pattern(self) -> None:
        if not self._connected:
            return
        self._pattern = ""
        self._view.set_pattern("")
        self._start_scan()

    def on_sort_changed(self, mode: str) -> None:
        if mode not in ("alpha", "type") or mode == self._sort:
            return
        self._sort = mode
        self._reapply()

    def on_type_toggled(self, typ: str, on: bool) -> None:
        self._types.add(typ) if on else self._types.discard(typ)
        self._reapply()

    def on_clear_type_filters(self) -> None:
        self._types.clear()
        self._reapply()

    def on_empty_action(self) -> None:
        self.on_clear_type_filters() if self._empty_kind == "types" else self.on_clear_pattern()

    def on_stop_clicked(self) -> None:
        if self._scanning:
            self._gen += 1
            self._finish("Stopped")

    def on_db_changed(self, db: int) -> None:
        if not self._connected or db == self._session.profile.db:
            return
        self._reselect = None
        self._gen += 1
        self._scanning = False
        self._connected = False
        self._view.reset_keys()
        self._value.clear()
        self._view.set_controls(False, False)
        self._reset_filters()
        self._events.on_state(self._profile.id, "connecting", f"Switching to DB {db}…")
        self._view.set_connection_state("connecting", f"Switching to DB {db}…")
        gen = self._gen
        self._watch(self._session.switch_db(db), lambda r: self._on_connected(r, gen))

    def on_key_selected(self, key: bytes, typ: str, ttl: int) -> None:
        self._reselect = None
        self._view.show_selected(f"{escape_name(key)}    {typ}    {describe_ttl(ttl)}")
        if not self._connected:
            if self._lost:
                self._value.unavailable()
            else:
                self._value.clear()
            return
        self._value.open(key)

    def on_folder_selected(self, name: str) -> None:
        self._reselect = None
        self._view.show_selected(name)
        self._value.clear()

    def on_closed(self) -> None:
        self._closed = True
        self._gen += 1
        self._value.close()
        if self._log:
            self._log.close()
        self._session.close()

    # ---- reconnect (T2.1) ------------------------------------------------------------
    def on_retry_now_clicked(self) -> None:
        self._session.retry_now()

    def on_stop_reconnect_clicked(self) -> None:
        self._session.stop_reconnect()

    def on_toggle_log(self) -> None:
        if self._log:
            self._log.on_toggle()

    def _state_from_worker(self, st: ConnStatus) -> None:
        """Called on the thread that changed the state: hop to the UI thread."""
        if self._scheduler is not None:
            self._scheduler.post_delayed(0, lambda: self.on_conn_state(st))
        else:
            self.on_conn_state(st)

    def on_conn_state(self, st: ConnStatus) -> None:
        if self._closed:
            return
        p = self._profile
        if st.state is ConnState.RECONNECTING:
            if not self._lost:
                self._lost = True
                self._resume_key = self._value.current_key()
                was_scanning = self._scanning
                self._gen += 1                       # drop in-flight scan pages
                self._scanning = False
                self._connected = False
                self._view.set_controls(False, False)
                self._view.set_stale(True, time.strftime("Stale · %H:%M:%S"))
                if was_scanning:
                    self._view.show_progress(self._loaded, self._total(), False, "Connection lost: scan interrupted (partial)")
            self._events.on_state(p.id, "reconnecting", f"Reconnecting · DB {self._session.profile.db}")
            self._view.set_connection_state("reconnecting", "Reconnecting…")
            self._tick_token += 1
            self._tick(self._tick_token, st, time.monotonic())
        elif st.state in (ConnState.STOPPED, ConnState.FAILED) and self._lost:
            self._tick_token += 1
            n = st.attempt
            why = f" Server said: {st.error}" if st.error else ""
            text = (f"Could not reconnect after {n} attempt{'s' if n != 1 else ''}.{why}" if st.state is ConnState.FAILED
                    else f"Reconnecting stopped.{why}")
            self._events.on_state(p.id, "failed", "Disconnected")
            self._view.set_connection_state("disconnected", "Disconnected")
            self._view.set_reconnect_banner(text, "error", True, False)
        elif st.state is ConnState.CONNECTED and self._lost:
            self._lost = False
            self._tick_token += 1
            self._view.set_stale(False)
            self._view.set_reconnect_banner("✓ Reconnected", "ok", False, False)
            if self._scheduler is not None:
                tok = self._tick_token
                self._scheduler.post_delayed(4000, lambda: self._clear_toast(tok))
            key = self._resume_key
            self._gen += 1
            self._reselect = key
            self._on_connected(self._session.info, self._gen)     # refresh keyspace and rescan with the same pattern
            if key:
                self._value.open(key)

    def _clear_toast(self, token: int) -> None:
        if token == self._tick_token and not self._lost and not self._closed:
            self._view.set_reconnect_banner("", "", False, False)

    def _tick(self, token: int, st: ConnStatus, t0: float) -> None:
        if token != self._tick_token or self._closed or not self._lost:
            return
        left = max(0, round((st.retry_in or 0) - (time.monotonic() - t0)))
        if st.retry_in is not None and left > 0:
            text = f"Connection lost. Reconnecting in {left}s (attempt {st.attempt})"
        else:
            text = f"Reconnecting… (attempt {st.attempt})"
        self._view.set_reconnect_banner(text, "warn", True, True)
        if self._scheduler is not None and left > 0:
            self._scheduler.post_delayed(1000, lambda: self._tick(token, st, t0))

    # ---- connect ---------------------------------------------------------------
    def _connect(self) -> None:
        self._gen += 1
        gen = self._gen
        self._view.set_controls(False, False)
        self._reset_filters()
        self._events.on_state(self._profile.id, "connecting", "Connecting…")
        self._view.set_connection_state("connecting", "Connecting…")
        self._watch(self._session.connect(), lambda r: self._on_connected(r, gen))

    def _on_connected(self, result: object, gen: int) -> None:
        if gen != self._gen or self._closed:
            return
        if isinstance(result, BaseException):
            if self._lost or isinstance(result, ConnectionLost):
                return                  # the reconnect flow (on_conn_state) owns this
            label, message = classify_error(result)
            self._connected = False
            self._events.on_state(self._profile.id, "failed", label)
            self._view.set_connection_state("failed", label)
            self._view.show_connect_error(f"{label[:1].upper()}{label[1:]}: {message}", str(result))
            self._view.set_controls(False, False)
            return
        info: SessionInfo = result  # type: ignore[assignment]
        self._connected = True
        self._dbsize = info.dbsize
        self._events.on_state(self._profile.id, "connected", "Connected")
        self._view.set_connection_state("connected", "Connected")
        self._view.set_server_info(f"{info.product} {info.version}  RESP{info.protocol}  ·  DB {info.db}")
        self._show_databases(info.databases, info.db)
        self._start_scan()

    # ---- scan ------------------------------------------------------------------
    def _start_scan(self) -> None:
        self._gen += 1
        self._scanning = True
        self._loaded = 0
        self._view.reset_keys()
        self._value.clear()
        self._view.set_controls(False, True)
        self._view.show_progress(0, self._total(), True, "")
        self._request(0, self._gen)

    def _request(self, cursor: int, gen: int) -> None:
        match = self._pattern or None
        self._watch(self._session.scan_page(cursor, match, PAGE_COUNT), lambda r: self._on_page(r, gen))

    def _on_page(self, result: object, gen: int) -> None:
        if gen != self._gen or self._closed:
            return
        if isinstance(result, BaseException):
            label, message = classify_error(result)
            self._scanning = False
            self._view.show_scan_error(f"Scan failed ({label}): {message}  {result}")
            self._view.set_controls(True, False)
            return
        page: ScanPage = result  # type: ignore[assignment]
        if page.keys:
            self._view.add_keys(page.keys, page.types, page.ttls)
            self._loaded += len(page.keys)
        if page.cursor == 0:
            self._finish("")
        elif self._loaded >= MAX_KEYS:
            self._finish(f"Stopped at {MAX_KEYS:,} keys. Narrow the pattern to see the rest")
        else:
            self._view.show_progress(self._loaded, self._total(), True, "")
            self._push_filters()
            self._request(page.cursor, gen)

    def _show_databases(self, databases: dict[int, int], current: int) -> None:
        # every database with keys, plus the current one even when it is empty
        merged = dict(databases)
        merged.setdefault(current, 0)
        self._events.on_databases(self._profile.id, sorted(merged.items()), current)

    def _on_keyspace(self, result: object, gen: int) -> None:
        if gen != self._gen or self._closed or isinstance(result, BaseException):
            return
        self._dbsize = result.get(self._session.profile.db, self._dbsize)  # type: ignore[union-attr]
        self._show_databases(result, self._session.profile.db)  # type: ignore[arg-type]

    def _total(self) -> int | None:
        """The key count to compare progress with: unknown while a pattern narrows the scan."""
        return None if self._pattern else self._dbsize

    def _filters_visible(self) -> bool:
        return self._sort == "type"

    def _push_filters(self) -> None:
        self._view.set_type_filters(sorted(self._types), self._view.type_counts(), self._filters_visible())

    def _reset_filters(self) -> None:
        self._types.clear()
        self._view.set_type_filters([], {}, self._filters_visible())

    def _reapply(self) -> None:
        """Sort mode or type filter changed: rebuild the shown tree from the loaded keys (no rescan)."""
        self._view.set_sort_mode(self._sort)
        if not self._connected:
            self._push_filters()
            return
        ordered = self._view.apply_view(self._sort, sorted(self._types), not self._scanning)
        self._view.show_selected("")
        self._value.clear()    # the shown rows changed, so the selection is dropped
        self._push_filters()
        if not self._scanning:
            self._show_result("" if ordered else "Large result: shown in scan order")

    def _show_result(self, note: str) -> None:
        shown = self._view.shown_count()
        if self._types and shown < self._loaded and not note:
            note = f"{shown:,} shown by the type filter"
        self._view.show_progress(self._loaded, self._total(), False, note)
        if self._loaded and shown == 0:
            self._empty_kind = "types"
            names = ", ".join(sorted(self._types))
            self._view.show_empty(f"No keys of type {names}\n{self._loaded:,} loaded keys are hidden by the type filter.", "types")
        elif self._loaded:
            self._view.show_tree()

    def _restore_selection(self) -> None:
        key, self._reselect = self._reselect, None
        if key is None:
            return
        meta = self._view.select_key(key)
        if meta:
            self._view.show_selected(f"{escape_name(key)}    {meta[0]}    {describe_ttl(meta[1])}")

    def _finish(self, note: str) -> None:
        self._scanning = False
        self._watch(self._session.keyspace(), lambda r, g=self._gen: self._on_keyspace(r, g))
        sorted_ok = self._view.finish_keys(self._sort, sorted(self._types))
        if not note and not sorted_ok:
            note = "Large result: shown in scan order"
        self._view.set_controls(True, False)
        self._push_filters()
        if self._loaded == 0 and not note:
            self._view.show_progress(0, self._total(), False, "")
            self._empty_kind = "pattern" if self._pattern else ""
            if self._pattern:
                self._view.show_empty(f"No keys match “{self._pattern}”\nCheck the pattern, or clear it to see every key.", "pattern")
            else:
                self._view.show_empty("This database is empty.", "")
        else:
            self._show_result(note)
            self._restore_selection()
