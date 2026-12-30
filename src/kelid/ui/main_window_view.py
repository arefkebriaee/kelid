"""Qt main window view: Servers menu, left sidebar (servers › databases) and one browser panel per open server.

Only gets/sets widgets and forwards events to the presenter.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import (QAction, QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap,
                           QShortcut)
from PySide6.QtWidgets import (QLabel, QMainWindow, QMenu, QMessageBox, QSplitter, QStackedWidget,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from kelid.ui import theme
from kelid.ui.main_window_presenter import ServerRow

_ROLE = Qt.ItemDataRole.UserRole          # server id (server items) / db number (database items)
_KIND = Qt.ItemDataRole.UserRole + 1      # "server" | "db" | "note"
_SERVER_ID = Qt.ItemDataRole.UserRole + 2  # owning server id (database / note items)
_COLOR = Qt.ItemDataRole.UserRole + 3      # the server's environment colour (server items)
_ADDRESS = Qt.ItemDataRole.UserRole + 4    # the server's tooltip text (server items)
_DOT = {"connected": "#5FD38D", "connecting": "#F5B544", "reconnecting": "#F5B544", "failed": "#FF8A80"}


class MainWindowView(QMainWindow):
    def __init__(self):
        super().__init__()
        self.presenter = None
        self.resize(1100, 680)
        self.setMinimumSize(*theme.MIN_WINDOW)

        self.sidebar = QTreeWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setHeaderHidden(True)
        self.sidebar.setMinimumWidth(theme.MIN_SIDEBAR_W)
        self.sidebar.setIndentation(14)
        self.sidebar.setExpandsOnDoubleClick(False)
        self.sidebar.setUniformRowHeights(False)

        self.hint = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="muted")
        self.panels = QStackedWidget()
        self.panels.addWidget(self.hint)
        self._panels: dict[str, QWidget] = {}

        split = QSplitter()
        split.addWidget(self.sidebar)
        split.addWidget(self.panels)
        split.setStretchFactor(1, 1)
        split.setSizes([280, 820])
        split.setChildrenCollapsible(False)
        split.setHandleWidth(theme.HANDLE_W)
        body = QWidget()                                   # the update banner (hidden by default) sits above the splitter
        self._body = QVBoxLayout(body)
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(0)
        self._body.addWidget(split, 1)
        self.setCentralWidget(body)

        self.logo = logo = QLabel(objectName="appLogo")      # the brand mark, left of the menus (like an IDE's title row)
        logo.setPixmap(QIcon((Path(__file__).parent / "assets" / "kelid.svg").as_posix()).pixmap(QSize(22, 22)))
        logo.setContentsMargins(6, 0, 4, 0)
        self.menuBar().setCornerWidget(logo, Qt.Corner.TopLeftCorner)
        logo.show()

        menu = self.menuBar().addMenu("&Servers")
        self.add_action = QAction("&Add server…", self, shortcut=QKeySequence.StandardKey.New)
        self.open_action = QAction("&Open server", self, shortcut="Ctrl+O")
        self.close_action = QAction("&Close connection", self, shortcut="Ctrl+W")
        self.edit_action = QAction("&Edit server…", self, shortcut="Ctrl+E")
        self.delete_action = QAction("&Delete server…", self, shortcut=QKeySequence.StandardKey.Delete)
        self.databases_action = QAction("Data&bases…", self)
        self.show_all_dbs_action = QAction("Show all databases", self)
        quit_action = QAction("&Quit", self, shortcut=QKeySequence.StandardKey.Quit)
        for a in (self.add_action, self.open_action, self.close_action, self.edit_action, self.delete_action):
            menu.addAction(a)
        menu.addSeparator()
        self.settings_action = QAction("Se&ttings…", self, shortcut="Ctrl+,")
        menu.addAction(self.settings_action)
        menu.addAction(quit_action)
        quit_action.triggered.connect(self.close)
        self.log_action = QAction("&Command log", self, shortcut="Ctrl+Shift+L")
        self.log_action.setEnabled(False)
        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(self.log_action)
        self.log_action.triggered.connect(lambda: self.presenter.on_toggle_command_log())
        self.guide_action = QAction("&User guide", self, shortcut=QKeySequence.StandardKey.HelpContents)
        self.updates_action = QAction("Check for &updates…", self)
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(self.guide_action)
        self.shortcuts_action = QAction("&Keyboard shortcuts\tCtrl+?", self)     # the keys are bound below
        # Ctrl with the "?" key, Shift or not. "?" reaches Qt differently by platform and layout; if two forms
        # match one press, Qt says "ambiguous"
        for sequence in ("Ctrl+/", "Ctrl+?", "Ctrl+Shift+?", "Ctrl+Shift+/"):
            keys = QShortcut(QKeySequence(sequence), self)
            keys.setContext(Qt.ShortcutContext.ApplicationShortcut)                  # also in the Pub/Sub window
            keys.activated.connect(self.shortcuts_action.trigger)
            keys.activatedAmbiguously.connect(self.shortcuts_action.trigger)
        help_menu.addAction(self.shortcuts_action)
        help_menu.addAction(self.updates_action)
        self.about_action = QAction("&About Kelid", self)
        help_menu.addSeparator()
        help_menu.addAction(self.about_action)
        self.about_action.triggered.connect(lambda: self.presenter.on_show_about())
        self.guide_action.triggered.connect(lambda: self.presenter.on_show_guide())
        self.shortcuts_action.triggered.connect(lambda: self.presenter.on_show_shortcuts())
        self.updates_action.triggered.connect(lambda: self.presenter.on_show_updates())

        self.add_action.triggered.connect(lambda: self.presenter.on_add_server())
        self.settings_action.triggered.connect(lambda: self.presenter.on_show_settings())
        self.open_action.triggered.connect(lambda: self.presenter.on_open_server())
        self.databases_action.triggered.connect(lambda: self.presenter.on_choose_databases())
        self.show_all_dbs_action.triggered.connect(lambda: self.presenter.on_show_all_databases())
        self.sidebar.itemClicked.connect(self._clicked)
        self.close_action.triggered.connect(lambda: self.presenter.on_close_server())
        self.edit_action.triggered.connect(lambda: self.presenter.on_edit_server())
        self.delete_action.triggered.connect(lambda: self.presenter.on_delete_server())
        self.sidebar.currentItemChanged.connect(self._current_changed)
        self.sidebar.itemActivated.connect(self._activated)
        self.sidebar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sidebar.customContextMenuRequested.connect(self._context_menu)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def add_banner(self, banner: QWidget) -> None:
        """Wiring hook for the composition root: the update banner, shown above the panels."""
        self._body.insertWidget(0, banner)

    def add_panel(self, profile_id: str, panel: QWidget) -> None:
        """Wiring hook for the composition root: registers a server's browser panel."""
        self._panels[profile_id] = panel
        self.panels.addWidget(panel)

    def closeEvent(self, e) -> None:
        self.presenter.on_window_closed()
        super().closeEvent(e)

    # ---- widget events -> presenter ----------------------------------------
    def _current_changed(self, cur: QTreeWidgetItem | None, _prev) -> None:
        if cur is None:
            self.presenter.on_selection_changed(None)
            return
        kind = cur.data(0, _KIND)
        if kind == "server":
            self.presenter.on_selection_changed(cur.data(0, _ROLE))
        elif kind == "db":
            self.presenter.on_database_selected(cur.data(0, _SERVER_ID), cur.data(0, _ROLE))
        else:
            self.presenter.on_selection_changed(cur.data(0, _SERVER_ID))

    def _context_menu(self, pos) -> None:
        item = self.sidebar.itemAt(pos)
        menu = QMenu(self.sidebar)
        if item is None:
            menu.addAction(self.add_action)
        else:
            self.sidebar.setCurrentItem(item)  # the presenter learns the selection through the normal signal
            if item.data(0, _KIND) == "server":
                for a in (self.open_action, self.close_action, self.edit_action):
                    menu.addAction(a)
                if any(item.child(i).data(0, _KIND) == "db" for i in range(item.childCount())):
                    menu.addAction(self.databases_action)
                    menu.addAction(self.show_all_dbs_action)
                menu.addAction(self.delete_action)
            else:
                menu.addAction(self.close_action)
        menu.exec(self.sidebar.viewport().mapToGlobal(pos))

    def _clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        if item.data(0, _KIND) == "hidden_note":
            self.presenter.on_choose_databases()

    def _activated(self, item: QTreeWidgetItem, _col: int) -> None:
        if item.data(0, _KIND) == "hidden_note":
            self.presenter.on_choose_databases()
            return
        if item.data(0, _KIND) == "server":
            self.presenter.on_selection_changed(item.data(0, _ROLE))
            self.presenter.on_open_server()
            item.setExpanded(True)

    # ---- view API used by the presenter -----------------------------------
    def set_title(self, text: str) -> None:
        self.setWindowTitle(text)

    def show_servers(self, rows: list[ServerRow]) -> None:
        self.sidebar.blockSignals(True)
        self.sidebar.clear()
        for r in rows:
            item = QTreeWidgetItem([f"{r.name}\n{r.subtitle}"])
            item.setData(0, _ROLE, r.id)
            item.setData(0, _KIND, "server")
            item.setData(0, _COLOR, r.color)
            item.setData(0, _ADDRESS, f"{r.name}\n{r.subtitle}    {r.flags}")
            item.setIcon(0, _swatch(r.color, ""))
            item.setToolTip(0, f"{r.name}\n{r.subtitle}    {r.flags}")
            item.setForeground(0, QColor("#E8EAF0"))
            self.sidebar.addTopLevelItem(item)
        self.sidebar.blockSignals(False)

    def select_server(self, profile_id: str) -> None:
        item = self._server_item(profile_id)
        if item:
            self.sidebar.blockSignals(True)
            self.sidebar.setCurrentItem(item)
            self.sidebar.blockSignals(False)

    def set_server_actions_enabled(self, enabled: bool, can_close: bool) -> None:
        self.open_action.setEnabled(enabled)
        self.edit_action.setEnabled(enabled)
        self.delete_action.setEnabled(enabled)
        self.close_action.setEnabled(can_close)

    def set_log_action_enabled(self, enabled: bool) -> None:
        self.log_action.setEnabled(enabled)

    def show_empty_hint(self, visible: bool) -> None:
        self.hint.setText("No servers yet.\nUse Servers › Add server… (Ctrl+N) to add one.\nPress F1 for the user guide."
                          if visible else "Double-click a server on the left to connect.\nIts databases appear under it.")

    def show_panel(self, profile_id: str | None) -> None:
        self.panels.setCurrentWidget(self._panels.get(profile_id, self.hint) if profile_id else self.hint)

    def remove_panel(self, profile_id: str) -> None:
        panel = self._panels.pop(profile_id, None)
        if panel is not None:
            self.panels.removeWidget(panel)
            panel.deleteLater()

    def set_server_state(self, profile_id: str, state: str, text: str) -> None:
        item = self._server_item(profile_id)
        if item is None:
            return
        self._clear_children(item)
        item.setIcon(0, _swatch(item.data(0, _COLOR) or "#8B93FF", state))
        item.setToolTip(0, f"{item.data(0, _ADDRESS)}\n{text}")
        if state != "connected":
            note = QTreeWidgetItem([("⟳ " + text) if state == "reconnecting" else text if state == "connecting"
                                    else f"✕ {text} (see the panel)"])
            note.setData(0, _KIND, "note")
            note.setData(0, _SERVER_ID, profile_id)
            note.setFlags(Qt.ItemFlag.ItemIsEnabled)
            note.setForeground(0, QColor({"connecting": "#9AA1B2", "reconnecting": "#F5B544"}.get(state, "#FF8A80")))
            item.addChild(note)
            item.setExpanded(True)

    def show_databases(self, profile_id: str, databases: list[tuple[int, int]], current: int, more: int = 0,
                       hidden: int = 0, hidden_with_keys: int = 0) -> None:
        item = self._server_item(profile_id)
        if item is None:
            return
        cur = self.sidebar.currentItem()
        reselect = cur is not None and cur.parent() is item
        self.sidebar.blockSignals(True)
        self._clear_children(item)
        for db, keys in databases:
            what = "empty" if keys == 0 else f"{keys:,} key" + ("" if keys == 1 else "s")
            child = QTreeWidgetItem([f"DB {db}   ·   {what}"])
            child.setToolTip(0, f"Database {db} · {what} · click to open")
            if keys == 0:
                child.setForeground(0, QColor("#9AA1B2"))     # muted, but still plainly clickable
            child.setData(0, _ROLE, db)
            child.setData(0, _KIND, "db")
            child.setData(0, _SERVER_ID, profile_id)
            child.setIcon(0, _db_marker(item.data(0, _COLOR) or "#8B93FF"))
            if db == current:
                f = QFont(child.font(0))
                f.setBold(True)
                child.setFont(0, f)
            item.addChild(child)
            if db == current and (reselect or cur is None or cur is item):
                self.sidebar.setCurrentItem(child)
        if hidden > 0:
            extra = f" · {hidden_with_keys} with keys" if hidden_with_keys else ""
            foot = QTreeWidgetItem([f"{hidden} hidden{extra} · Choose…"])
            foot.setData(0, _KIND, "hidden_note")
            foot.setData(0, _SERVER_ID, profile_id)
            foot.setIcon(0, _db_marker("transparent"))                  # an empty icon keeps the text in line with the rows
            foot.setForeground(0, QColor("#8B93FF" if hidden_with_keys else "#9AA1B2"))
            foot.setToolTip(0, "Databases you hid from this list. Click to change.")
            item.addChild(foot)
        if more > 0:
            note = QTreeWidgetItem([f"… {more:,} more databases, not listed"])
            note.setData(0, _KIND, "note")
            note.setData(0, _SERVER_ID, profile_id)
            note.setFlags(Qt.ItemFlag.ItemIsEnabled)
            note.setForeground(0, QColor("#9AA1B2"))
            note.setToolTip(0, "Only databases with keys, and the first 256, are listed")
            item.addChild(note)
        item.setExpanded(True)
        self.sidebar.blockSignals(False)

    def clear_databases(self, profile_id: str) -> None:
        item = self._server_item(profile_id)
        if item:
            self._clear_children(item)

    def confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.StandardButton.Yes

    def show_about(self, title: str, text: str) -> None:
        QMessageBox.about(self, title, text)

    def show_message(self, text: str) -> None:
        QMessageBox.warning(self, "Kelid", text)

    # ---- helpers ------------------------------------------------------------
    def _server_item(self, profile_id: str) -> QTreeWidgetItem | None:
        for i in range(self.sidebar.topLevelItemCount()):
            it = self.sidebar.topLevelItem(i)
            if it.data(0, _ROLE) == profile_id:
                return it
        return None

    def _clear_children(self, item: QTreeWidgetItem) -> None:
        self.sidebar.blockSignals(True)
        for c in item.takeChildren():
            del c
        self.sidebar.blockSignals(False)


def _db_marker(color: str) -> QIcon:
    """A narrow vertical bar in the server's color, shown only while the database row is selected."""
    shown = QPixmap(16, 16)
    shown.fill(Qt.GlobalColor.transparent)
    p = QPainter(shown)
    p.fillRect(0, 0, 4, 16, QColor(color))
    p.end()
    blank = QPixmap(16, 16)
    blank.fill(Qt.GlobalColor.transparent)
    icon = QIcon()
    icon.addPixmap(blank, QIcon.Mode.Normal)
    icon.addPixmap(shown, QIcon.Mode.Selected)
    return icon


def _swatch(color: str, state: str) -> QIcon:
    """The environment colour stripe, plus a status dot once the server has been opened (the text says it too)."""
    pm = QPixmap(26, 28)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.fillRect(0, 0, 8, 28, QColor(color))
    if state in _DOT:
        c = QColor(_DOT[state])
        if state == "connected":                       # filled dot
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawEllipse(13, 8, 12, 12)
        elif state == "failed":                        # cross
            p.setPen(QPen(c, 2))
            p.drawLine(14, 9, 24, 19)
            p.drawLine(24, 9, 14, 19)
        else:                                          # ring: busy
            p.setPen(QPen(c, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(14, 9, 10, 10)
    p.end()
    return QIcon(pm)
