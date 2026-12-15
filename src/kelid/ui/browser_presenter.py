"""Presenter for a server's key browser window. Never touches widgets: only calls view methods."""
from __future__ import annotations

import time
from typing import Callable, Protocol

from kelid.domain.profile import ConnectionProfile
from kelid.services.connection_tester import classify_error
from kelid.services.reconnect import ConnectionLost, ConnState, ConnStatus, Scheduler
from kelid.domain.decoders import escape_name
from kelid.domain.format import age_text, describe_ttl, full_time
from kelid.services.session import ScanPage, Session, SessionInfo
from kelid.ui.command_log_presenter import CommandLogPresenter
from kelid.ui.confirm_dialog_presenter import ConfirmHost, ConfirmSpec
from kelid.ui.edit_targets import EditRequest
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
    def select_key(self, key: bytes, scroll: bool = True) -> tuple[str, int] | None: ...  # highlight a loaded key
    def set_refresh_enabled(self, enabled: bool) -> None: ...
    def set_scan_button(self, label: str, tip: str) -> None: ...       # "Scan" first, "Refresh" after a scan
    def set_scan_caption(self, text: str, stale: bool, tip: str) -> None: ...   # "Last scanned 14:02:11 · 1,204 keys"
    def begin_staging(self) -> None: ...                               # a refresh scan builds off screen
    def stage_keys(self, keys: list[bytes], types: list[str], ttls: list[int]) -> None: ...
    def commit_staging(self, sort: str, types: list[str]): ...        # -> (sorted, (added, removed) | None)
    def discard_staging(self) -> None: ...
    def show_notice(self, text: str) -> None: ...                      # a message that clears itself
    def set_write_state(self, writing: bool, can_toggle: bool) -> None: ...   # badge, toggle and New key buttons
    def set_key_actions(self, enabled: bool, tip: str) -> None: ...          # the Key actions menu (rename / expiry / delete)


class BrowserEvents(Protocol):
    """Told about this server's connection and database list (the main window's sidebar)."""
    def on_state(self, profile_id: str, state: str, text: str) -> None: ...  # connecting|connected|failed
    def on_databases(self, profile_id: str, databases: list[tuple[int, int]], current: int) -> None: ...  # (db, keys)


class _NoEvents:
    def on_state(self, profile_id, state, text): pass
    def on_databases(self, profile_id, databases, current): pass


Watch = Callable[[object, Callable[[object], None]], None]
IDLE_REVERT_S = 15 * 60       # SAFE-012 default; configurable per profile later (OQ-4)


class BrowserPresenter:
    def __init__(self, view: BrowserView, session: Session, watch: Watch, profile: ConnectionProfile,
                 events: BrowserEvents | None = None, value: ValuePanelPresenter | None = None,
                 log: CommandLogPresenter | None = None, scheduler: Scheduler | None = None,
                 clock: Callable[[], float] = time.time, confirm: ConfirmHost | None = None,
                 editor: Callable[..., None] | None = None, key_ops: Callable[..., None] | None = None):
        self._view = view
        self._log = log
        self._confirm = confirm
        self._editor = editor          # editor(EditRequest, on_done): opens the editor / creator / delete flow
        self._key_ops = key_ops        # key_ops(op, key, type, on_done): rename / ttl / delete of the open key
        self._open: tuple[bytes, str] | None = None
        self._writing = False
        self._idle_token = 0
        self._scheduler = scheduler
        self._clock = clock
        self._refreshing = False       # a background rescan is running; the old list stays on screen until it ends
        self._rcount = 0               # keys staged by that rescan
        self._scanned_at: float | None = None
        self._scan_partial = False
        self._age_token = 0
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

    def _controls(self, can_scan: bool, can_stop: bool) -> None:
        self._view.set_controls(can_scan, can_stop)
        self._view.set_refresh_enabled(can_scan)

    # ---- events from the view -------------------------------------------------
    def on_opened(self) -> None:
        p = self._profile
        self._view.set_write_state(False, True)
        self._value.set_edit_host(self.on_edit_value)
        self._view.set_identity(p.name, p.env, p.effective_color(), f"{p.host}:{p.port}", p.tls and p.tls_skip_verify)
        if self._log:
            self._log.on_opened()
        self._connect()

    def on_retry_clicked(self) -> None:
        if not self._connected and not self._closed:
            self._connect()

    def on_scan_button(self, pattern: str) -> None:
        """The one Scan / Refresh button: a refresh once a scan has completed."""
        self.on_refresh_clicked(pattern)

    def on_refresh_key(self, pattern: str) -> None:
        """F5 / Ctrl+R: retry now while the reconnect banner is up, otherwise refresh the list."""
        if self._lost:
            self.on_retry_now_clicked()
        else:
            self.on_refresh_clicked(pattern)

    def on_refresh_clicked(self, pattern: str | None = None) -> None:
        if not self._connected or self._scanning or self._closed:
            return
        if self._scanned_at is None or (pattern is not None and pattern.strip() != self._pattern):
            self.on_scan_clicked(self._pattern if pattern is None else pattern)   # first scan, or a changed pattern
            return
        self._start_refresh()

    def on_key_clicked(self, key: bytes) -> None:
        if key == self._value.current_key():
            self._value.reload()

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
            if self._refreshing:
                self._abort_refresh()
                self._scanning = False
                self._controls(True, False)
                self._view.show_progress(self._loaded, self._total(), False, "Refresh cancelled, showing the previous list")
                self._update_age()
            else:
                self._finish("Stopped")

    def on_db_changed(self, db: int) -> None:
        if not self._connected or db == self._session.profile.db:
            return
        self._reselect = None
        self._gen += 1
        self._abort_refresh()
        self._scanned_at = None
        self._view.set_scan_button("Scan", "Scan keys (F5)")
        self._view.set_scan_caption("", False, "")
        self._scanning = False
        self._connected = False
        self._view.reset_keys()
        self._value.clear()
        self._controls(False, False)
        self._reset_filters()
        self._events.on_state(self._profile.id, "connecting", f"Switching to DB {db}…")
        self._view.set_connection_state("connecting", f"Switching to DB {db}…")
        gen = self._gen
        self._watch(self._session.switch_db(db), lambda r: self._on_connected(r, gen))

    # ---- write mode (SAFE-002, -004, -012): read-only unless the user turns writing on -----------------
    def on_toggle_write(self) -> None:
        if self._writing:
            self._set_write(False, None)
            return
        if self._confirm is None:
            return
        prod = self._profile.env == "prod"
        name = self._profile.name
        body = (f"Writing lets this window create and change data on {name} ({self._profile.env}, "
                f"{self._profile.host}:{self._profile.port}). Every write shows its exact command first."
                + (" This is a PRODUCTION server." if prod else ""))
        spec = ConfirmSpec("Enable writing", body, expected=name if prod else None, ok_label="Enable writing")
        self._confirm(spec, lambda: self._set_write(True, name if prod else None))

    def on_new_key(self) -> None:
        if self._writing and self._editor is not None:
            self.touch_write_activity()
            self._editor(EditRequest("create"), self._editor_done)

    def on_key_op(self, op: str) -> None:
        if self._writing and self._key_ops is not None and self._open is not None and self._connected:
            self.touch_write_activity()
            self._key_ops(op, self._open[0], self._open[1], self._editor_done)

    def _sync_key_actions(self) -> None:
        if self._open is None:
            tip = "Select a key first"
        elif not self._connected:
            tip = "Not connected"
        else:
            tip = ""
        self._view.set_key_actions(not tip, tip)

    def on_edit_value(self, request: EditRequest) -> None:
        if self._writing and self._editor is not None:
            self.touch_write_activity()
            self._editor(request, self._editor_done)

    def _editor_done(self, kind: str, key: bytes) -> None:
        """The editor finished: 'saved' / 'reload' re-read the open value; 'created' refreshes the list and opens it."""
        if kind == "key_gone":
            self._open = None
            self._sync_key_actions()
            self._value.clear()
            self.on_refresh_clicked()
        elif kind == "created":
            self._reselect = key
            self._value.open(key)
            self.on_refresh_clicked()
        else:
            self._value.reload()

    def touch_write_activity(self) -> None:
        """Any use of the window restarts the 15-minute idle timer of a prod session."""
        if self._writing and self._profile.env == "prod":
            self._arm_idle_revert()

    def _arm_idle_revert(self) -> None:
        if self._scheduler is None:
            return
        self._idle_token += 1
        tok = self._idle_token
        self._scheduler.post_delayed(IDLE_REVERT_S * 1000, lambda: self._idle_revert(tok))

    def _idle_revert(self, tok: int) -> None:
        if tok == self._idle_token and self._writing:
            self._set_write(False, None)
            self._view.show_notice("Writing was turned off after 15 minutes without use")

    def _set_write(self, on: bool, typed: str | None) -> None:
        self._watch(self._session.set_write_enabled(on, typed), lambda r: self._on_write_state(r))

    def _on_write_state(self, result: object) -> None:
        if isinstance(result, BaseException):
            self._view.show_notice(str(result) or "Could not change the write mode")
            return
        self._writing = bool(result)
        self._value.set_writable(self._writing)
        self._idle_token += 1
        self._view.set_write_state(self._writing, True)
        self._sync_key_actions()
        if self._writing and self._profile.env == "prod":
            self._arm_idle_revert()

    def on_key_selected(self, key: bytes, typ: str, ttl: int) -> None:
        self.touch_write_activity()
        self._reselect = None
        self._view.show_selected(f"{escape_name(key)}    {typ}    {describe_ttl(ttl)}")
        self._open = (key, typ)
        self._sync_key_actions()
        if not self._connected:
            if self._lost:
                self._value.unavailable()
            else:
                self._value.clear()
            return
        self._value.open(key)

    def on_folder_selected(self, name: str) -> None:
        self._reselect = None
        self._open = None
        self._sync_key_actions()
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
                self._abort_refresh()
                self._value.set_available(False)
                self._gen += 1                       # drop in-flight scan pages
                self._scanning = False
                self._connected = False
                self._controls(False, False)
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
            had_list = self._scanned_at is not None and self._loaded > 0
            self._on_connected(self._session.info, self._gen, resume=True)   # rescan with the same pattern
            if key:
                self._value.reload() if had_list else self._value.open(key)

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
        self._scanned_at = None
        gen = self._gen
        self._controls(False, False)
        self._reset_filters()
        self._events.on_state(self._profile.id, "connecting", "Connecting…")
        self._view.set_connection_state("connecting", "Connecting…")
        self._watch(self._session.connect(), lambda r: self._on_connected(r, gen))

    def _on_connected(self, result: object, gen: int, resume: bool = False) -> None:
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
            self._controls(False, False)
            return
        info: SessionInfo = result  # type: ignore[assignment]
        self._connected = True
        self._value.set_available(True)
        self._dbsize = info.dbsize
        self._events.on_state(self._profile.id, "connected", "Connected")
        self._view.set_connection_state("connected", "Connected")
        self._view.set_server_info(f"{info.product} {info.version}  RESP{info.protocol}  ·  DB {info.db}")
        self._show_databases(info.databases, info.db)
        if resume and self._scanned_at is not None and self._loaded > 0:
            self._start_refresh()                  # keep the old list on screen: it is swapped when the rescan ends
        else:
            self._start_scan()

    # ---- scan ------------------------------------------------------------------
    def _start_refresh(self) -> None:
        self._gen += 1
        self._scanning = True
        self._refreshing = True
        self._rcount = 0
        self._view.begin_staging()
        self._controls(False, True)
        self._view.set_scan_caption("Refreshing…", False, "")
        self._view.show_progress(0, self._total(), True, "")
        self._request(0, self._gen)

    def _abort_refresh(self) -> None:
        if self._refreshing:
            self._refreshing = False
            self._view.discard_staging()

    def _start_scan(self) -> None:
        self._abort_refresh()
        self._view.set_scan_caption("Scanning…", False, "")
        self._gen += 1
        self._scanning = True
        self._loaded = 0
        self._view.reset_keys()
        self._value.clear()
        self._controls(False, True)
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
            if self._refreshing:
                self._abort_refresh()
                self._view.show_scan_error(f"Refresh failed ({label}): {message}  {result}. Showing the previous list.")
            else:
                self._view.show_scan_error(f"Scan failed ({label}): {message}  {result}")
            self._update_age()
            self._controls(True, False)
            return
        page: ScanPage = result  # type: ignore[assignment]
        if page.keys:
            if self._refreshing:
                self._view.stage_keys(page.keys, page.types, page.ttls)
                self._rcount += len(page.keys)
            else:
                self._view.add_keys(page.keys, page.types, page.ttls)
                self._loaded += len(page.keys)
        n = self._rcount if self._refreshing else self._loaded
        if page.cursor == 0:
            self._finish("")
        elif n >= MAX_KEYS:
            self._finish(f"Stopped at {MAX_KEYS:,} keys. Narrow the pattern to see the rest")
        else:
            self._view.show_progress(n, self._total(), True, "")
            if not self._refreshing:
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
            key = self._value.current_key()
        if key is None:
            return
        meta = self._view.select_key(key, False)
        if meta:
            self._view.show_selected(f"{escape_name(key)}    {meta[0]}    {describe_ttl(meta[1])}")
        else:
            self._view.show_selected(f"{escape_name(key)}  ·  not in the list")

    def _update_age(self) -> None:
        if self._scanned_at is None:
            return
        text, stale = age_text("Last scanned", "Scanned", self._scanned_at, self._clock(), 600)
        tail = f" · {self._loaded:,} keys" + (" (partial)" if self._scan_partial else "")
        self._view.set_scan_caption(text + tail, stale, f"Scan finished {full_time(self._scanned_at)}")

    def _schedule_age(self) -> None:
        if self._scheduler is None:
            return
        self._age_token += 1
        tok = self._age_token
        self._scheduler.post_delayed(30_000, lambda: self._age_tick(tok))

    def _age_tick(self, token: int) -> None:
        if token != self._age_token or self._closed:
            return
        self._update_age()
        self._value.refresh_age()
        self._schedule_age()

    def _stamp(self, partial: bool) -> None:
        self._scanned_at = self._clock()
        self._scan_partial = partial
        self._update_age()
        self._view.set_scan_button("Refresh", "Refresh the key list (F5)")
        self._schedule_age()

    def _finish(self, note: str) -> None:
        self._scanning = False
        diff = None
        if self._refreshing:
            self._refreshing = False
            res = self._view.commit_staging(self._sort, sorted(self._types))
            sorted_ok, diff = res if res else (True, None)
            self._loaded = self._rcount
        else:
            sorted_ok = self._view.finish_keys(self._sort, sorted(self._types))
        self._watch(self._session.keyspace(), lambda r, g=self._gen: self._on_keyspace(r, g))
        self._stamp(note.startswith("Stopped"))
        if diff is not None:                       # only a refresh compares with an earlier list
            added, removed = diff
            self._view.show_notice(f"Refreshed: {added:,} added, {removed:,} removed" if added or removed
                                   else "Refreshed: no changes")
        if not note and not sorted_ok:
            note = "Large result: shown in scan order"
        self._controls(True, False)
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
