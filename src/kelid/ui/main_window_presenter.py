"""Presenter for the main window (server/database sidebar, panels, Servers menu). Never touches widgets."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from kelid.domain.profile import ConnectionProfile
from kelid.domain.ssh import secret_key
from kelid.services.profile_store import ProfileStore
from kelid.services.secret_store import SecretStore, SecretStoreError
from kelid.ui.browser_presenter import BrowserEvents, BrowserPresenter


@dataclass
class ServerRow:
    id: str
    name: str
    subtitle: str
    env: str
    color: str
    flags: str


class MainWindowView(Protocol):
    def set_title(self, text: str) -> None: ...
    def show_servers(self, rows: list[ServerRow]) -> None: ...
    def select_server(self, profile_id: str) -> None: ...
    def set_server_actions_enabled(self, enabled: bool, can_close: bool) -> None: ...  # Open+Edit+Delete / Close
    def set_log_action_enabled(self, enabled: bool) -> None: ...   # View › Command log
    def show_empty_hint(self, visible: bool) -> None: ...
    def show_panel(self, profile_id: str | None) -> None: ...      # None = the welcome page
    def remove_panel(self, profile_id: str) -> None: ...
    def set_server_state(self, profile_id: str, state: str, text: str) -> None: ...
    def show_databases(self, profile_id: str, databases: list[tuple[int, int]], current: int, more: int = 0,
                       hidden: int = 0, hidden_with_keys: int = 0) -> None: ...   # databases = the ones to show
    def clear_databases(self, profile_id: str) -> None: ...
    def confirm(self, title: str, text: str) -> bool: ...
    def show_message(self, text: str) -> None: ...
    def show_about(self, title: str, text: str) -> None: ...


# opens the Add/Edit dialog; calls on_saved(profile) after a successful save
DialogOpener = Callable[[ConnectionProfile | None, Callable[[ConnectionProfile], None]], None]
# builds the panel + session for a server and returns its presenter; events = the main presenter
BrowserOpener = Callable[[ConnectionProfile, "BrowserEvents"], "BrowserPresenter"]
# opens the Databases dialog: (server name, all databases (db, keys), current db, hidden dbs, on_apply(new hidden list))
DatabasesOpener = Callable[[str, list[tuple[int, int]], int, list[int], Callable[[list[int]], None]], None]


def row_from_profile(p: ConnectionProfile) -> ServerRow:
    flags = [p.env.upper()]
    if p.tls:
        flags.append("TLS" + (" (unverified)" if p.tls_skip_verify else ""))
    return ServerRow(p.id, p.name, f"{p.host}:{p.port}  DB {p.db}", p.env, p.effective_color(), " · ".join(flags))


class MainWindowPresenter:
    def __init__(self, view: MainWindowView, store: ProfileStore, secrets: SecretStore,
                 open_dialog: DialogOpener, open_browser: BrowserOpener,
                 open_guide: Callable[[], None] = lambda: None, open_updates: Callable[[], None] = lambda: None,
                 version: str = "", open_databases: DatabasesOpener = lambda *a: None,
                 open_settings: Callable[[], None] = lambda: None,
                 open_shortcuts: Callable[[], None] = lambda: None):
        self._view = view
        self._store = store
        self._secrets = secrets
        self._open_dialog = open_dialog
        self._open_browser = open_browser
        self._open_guide = open_guide
        self._open_updates = open_updates
        self._version = version
        self._open_databases = open_databases
        self._open_settings = open_settings
        self._open_shortcuts = open_shortcuts
        self._profiles: list[ConnectionProfile] = []
        self._selected: str | None = None
        self._open: dict[str, BrowserPresenter] = {}
        self._state: dict[str, tuple[str, str]] = {}
        self._dbs: dict[str, tuple[list[tuple[int, int]], int, int]] = {}

    def on_opened(self) -> None:
        self._view.set_title("Kelid")
        try:
            self._profiles = self._store.load()
        except (OSError, ValueError) as exc:
            self._profiles = []
            self._view.show_message(f"Could not read the saved servers: {exc}")
        self._refresh()

    def on_add_server(self) -> None:
        self._open_dialog(None, self._after_save)

    def on_show_settings(self) -> None:
        self._open_settings()

    def on_show_shortcuts(self) -> None:
        self._open_shortcuts()

    def on_show_guide(self) -> None:
        self._open_guide()

    def on_show_about(self) -> None:
        self._view.show_about("About Kelid", f"<b>Kelid {self._version}</b><br>A desktop client for Redis and Valkey.<br>"
                              "MIT licensed. An independent project, not affiliated with Redis Ltd. or the Valkey project.")

    def on_show_updates(self) -> None:
        self._open_updates()

    def on_open_server(self) -> None:
        p = self._current()
        if not p:
            return
        if p.id not in self._open:
            self._open[p.id] = self._open_browser(p, self)
        self._view.show_panel(p.id)
        self._sync_actions()

    def on_close_server(self) -> None:
        if self._selected in self._open:
            self._close(self._selected)
            self._view.show_panel(None)
            self._sync_actions()

    def on_toggle_command_log(self) -> None:
        if self._selected in self._open:
            self._open[self._selected].on_toggle_log()

    def on_database_selected(self, profile_id: str, db: int) -> None:
        self._selected = profile_id
        if profile_id in self._open:
            self._view.show_panel(profile_id)
            self._open[profile_id].on_db_changed(db)
        self._sync_actions()

    def on_window_closed(self) -> None:
        for pid in list(self._open):
            self._open.pop(pid).on_closed()

    # ---- BrowserEvents (from each open server's presenter)
    def on_state(self, profile_id: str, state: str, text: str) -> None:
        if profile_id not in self._open:
            return
        self._state[profile_id] = (state, text)
        if state in ("failed", "disconnected"):
            self._dbs.pop(profile_id, None)
        self._view.set_server_state(profile_id, state, text)

    def on_databases(self, profile_id: str, databases: list[tuple[int, int]], current: int, more: int = 0) -> None:
        if profile_id in self._open:
            self._dbs[profile_id] = (databases, current, more)
            self._show_dbs(profile_id)

    def on_choose_databases(self) -> None:
        p = self._current()
        if p is None or p.id not in self._dbs:
            return
        rows, current, _more = self._dbs[p.id]
        self._open_databases(p.name, rows, current, list(p.hidden_dbs), lambda hidden, pid=p.id: self._set_hidden(pid, hidden))

    def on_show_all_databases(self) -> None:
        p = self._current()
        if p is not None:
            self._set_hidden(p.id, [])

    def on_edit_server(self) -> None:
        p = self._current()
        if p:
            if p.id in self._open:
                self._view.show_message("Changes apply the next time you open this server (Servers › Close connection first).")
            self._open_dialog(p, self._after_save)

    def on_delete_server(self) -> None:
        p = self._current()
        if not p:
            return
        if not self._view.confirm("Delete server", f'Delete "{p.name}"? Its saved password is removed too.'):
            return
        self._close(p.id)
        try:
            self._secrets.delete(p.id)
            for i, hop in enumerate(p.ssh):
                if hop.has_secret:
                    self._secrets.delete(secret_key(p.id, i))
        except SecretStoreError as exc:
            self._view.show_message(str(exc))
        self._store.remove(p.id)
        self._profiles = [x for x in self._profiles if x.id != p.id]
        self._selected = None
        self._view.show_panel(None)
        self._refresh()

    def on_selection_changed(self, profile_id: str | None) -> None:
        self._selected = profile_id
        if profile_id in self._open:
            self._view.show_panel(profile_id)
        self._sync_actions()

    # ---- internals
    def _show_dbs(self, pid: str) -> None:
        """Send the sidebar the databases to show; the ones the user hid are counted in the footer instead."""
        rows, current, more = self._dbs[pid]
        profile = next((p for p in self._profiles if p.id == pid), None)
        hidden = set(profile.hidden_dbs) if profile and len(rows) > 1 else set()      # cluster: DB 0 only, nothing to hide
        shown = [r for r in rows if r[0] not in hidden or r[0] == current]
        gone = [r for r in rows if r[0] in hidden and r[0] != current]
        self._view.show_databases(pid, shown, current, more, len(gone), sum(1 for _d, n in gone if n))

    def _set_hidden(self, pid: str, hidden: list[int]) -> None:
        profile = next((p for p in self._profiles if p.id == pid), None)
        if profile is None:
            return
        profile.hidden_dbs = sorted(set(hidden))
        try:
            self._store.upsert(profile)
        except OSError as exc:
            self._view.show_message(f"Could not save the choice: {exc}")
        if pid in self._dbs:
            self._show_dbs(pid)

    def _after_save(self, profile: ConnectionProfile) -> None:
        for i, p in enumerate(self._profiles):
            if p.id == profile.id:
                self._profiles[i] = profile
                break
        else:
            self._profiles.append(profile)
        self._selected = profile.id
        self._refresh()

    def _close(self, profile_id: str) -> None:
        pres = self._open.pop(profile_id, None)
        if pres:
            pres.on_closed()
            self._view.remove_panel(profile_id)
            self._view.clear_databases(profile_id)
        self._state.pop(profile_id, None)
        self._dbs.pop(profile_id, None)

    def _sync_actions(self) -> None:
        self._view.set_server_actions_enabled(self._current() is not None, self._selected in self._open)
        self._view.set_log_action_enabled(self._selected in self._open)

    def _current(self) -> ConnectionProfile | None:
        return next((p for p in self._profiles if p.id == self._selected), None)

    def _refresh(self) -> None:
        self._view.show_servers([row_from_profile(p) for p in self._profiles])
        self._view.show_empty_hint(not self._profiles)
        if self._selected and self._current():
            self._view.select_server(self._selected)
        else:
            self._selected = None
        for pid in self._open:           # the sidebar was rebuilt: put the open servers' state back
            if pid in self._state:
                self._view.set_server_state(pid, *self._state[pid])
            if pid in self._dbs:
                self._show_dbs(pid)
        self._sync_actions()
