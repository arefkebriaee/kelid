"""Presenter for a server's key browser window. Never touches widgets: only calls view methods."""
from __future__ import annotations

from typing import Callable, Protocol

from kelid.domain.profile import ConnectionProfile
from kelid.services.connection_tester import classify_error
from kelid.services.session import ScanPage, Session, SessionInfo

PAGE_COUNT = 1000
MAX_KEYS = 1_000_000


class BrowserView(Protocol):
    def set_identity(self, name: str, env: str, color: str, address: str, tls_unverified: bool) -> None: ...
    def set_connection_state(self, state: str, text: str) -> None: ...  # connecting|connected|failed
    def show_connect_error(self, headline: str, detail: str) -> None: ...
    def set_server_info(self, text: str) -> None: ...
    def set_controls(self, can_scan: bool, can_stop: bool) -> None: ...
    def reset_keys(self) -> None: ...
    def add_keys(self, keys: list[bytes], types: list[str], ttls: list[int]) -> None: ...
    def finish_keys(self) -> bool: ...  # True if the view sorted them
    def show_progress(self, loaded: int, dbsize: int | None, scanning: bool, note: str) -> None: ...
    def show_scan_error(self, text: str) -> None: ...
    def show_selected(self, text: str) -> None: ...


class BrowserEvents(Protocol):
    """Told about this server's connection and database list (the main window's sidebar)."""
    def on_state(self, profile_id: str, state: str, text: str) -> None: ...  # connecting|connected|failed
    def on_databases(self, profile_id: str, databases: list[tuple[int, int]], current: int) -> None: ...  # (db, keys)


class _NoEvents:
    def on_state(self, profile_id, state, text): pass
    def on_databases(self, profile_id, databases, current): pass


Watch = Callable[[object, Callable[[object], None]], None]


def describe_ttl(ttl: int) -> str:
    return "no TTL" if ttl < 0 else f"TTL {ttl}s"


class BrowserPresenter:
    def __init__(self, view: BrowserView, session: Session, watch: Watch, profile: ConnectionProfile,
                 events: BrowserEvents | None = None):
        self._view = view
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

    # ---- events from the view -------------------------------------------------
    def on_opened(self) -> None:
        p = self._profile
        self._view.set_identity(p.name, p.env, p.effective_color(), f"{p.host}:{p.port}", p.tls and p.tls_skip_verify)
        self._connect()

    def on_retry_clicked(self) -> None:
        if not self._connected and not self._closed:
            self._connect()

    def on_scan_clicked(self, pattern: str) -> None:
        if not self._connected:
            return
        self._pattern = pattern.strip()
        self._start_scan()

    def on_stop_clicked(self) -> None:
        if self._scanning:
            self._gen += 1
            self._finish("Stopped")

    def on_db_changed(self, db: int) -> None:
        if not self._connected or db == self._session.profile.db:
            return
        self._gen += 1
        self._scanning = False
        self._connected = False
        self._view.reset_keys()
        self._view.set_controls(False, False)
        self._events.on_state(self._profile.id, "connecting", f"Switching to DB {db}…")
        self._view.set_connection_state("connecting", f"Switching to DB {db}…")
        gen = self._gen
        self._watch(self._session.switch_db(db), lambda r: self._on_connected(r, gen))

    def on_key_selected(self, key: bytes, typ: str, ttl: int) -> None:
        self._view.show_selected(f"{key.decode('utf-8', 'backslashreplace')}    {typ}    {describe_ttl(ttl)}")

    def on_folder_selected(self, name: str) -> None:
        self._view.show_selected(name)

    def on_closed(self) -> None:
        self._closed = True
        self._gen += 1
        self._session.close()

    # ---- connect ---------------------------------------------------------------
    def _connect(self) -> None:
        self._gen += 1
        gen = self._gen
        self._view.set_controls(False, False)
        self._events.on_state(self._profile.id, "connecting", "Connecting…")
        self._view.set_connection_state("connecting", "Connecting…")
        self._watch(self._session.connect(), lambda r: self._on_connected(r, gen))

    def _on_connected(self, result: object, gen: int) -> None:
        if gen != self._gen or self._closed:
            return
        if isinstance(result, BaseException):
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
        self._view.set_controls(False, True)
        self._view.show_progress(0, self._dbsize, True, "")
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
            self._view.show_progress(self._loaded, self._dbsize, True, "")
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

    def _finish(self, note: str) -> None:
        self._scanning = False
        self._watch(self._session.keyspace(), lambda r, g=self._gen: self._on_keyspace(r, g))
        sorted_ok = self._view.finish_keys()
        if not note and not sorted_ok:
            note = "Large result: shown in scan order"
        self._view.show_progress(self._loaded, self._dbsize, False, note)
        self._view.set_controls(True, False)
