"""Qt main window view: Servers menu, left sidebar (servers › databases) and one browser panel per open server.

Only gets/sets widgets and forwards events to the presenter.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (QLabel, QMainWindow, QMenu, QMessageBox, QSplitter, QStackedWidget,
                               QTreeWidget, QTreeWidgetItem, QWidget)

from kelid.ui.main_window_presenter import ServerRow

_ROLE = Qt.ItemDataRole.UserRole          # server id (server items) / db number (database items)
_KIND = Qt.ItemDataRole.UserRole + 1      # "server" | "db" | "note"
_SERVER_ID = Qt.ItemDataRole.UserRole + 2  # owning server id (database / note items)


class MainWindowView(QMainWindow):
    def __init__(self):
        super().__init__()
        self.presenter = None
        self.resize(1100, 680)

        self.sidebar = QTreeWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setHeaderHidden(True)
        self.sidebar.setMinimumWidth(220)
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
        self.setCentralWidget(split)

        menu = self.menuBar().addMenu("&Servers")
        self.add_action = QAction("&Add server…", self, shortcut=QKeySequence.StandardKey.New)
        self.open_action = QAction("&Open server", self, shortcut="Ctrl+O")
        self.close_action = QAction("&Close connection", self, shortcut="Ctrl+W")
        self.edit_action = QAction("&Edit server…", self, shortcut="Ctrl+E")
        self.delete_action = QAction("&Delete server…", self, shortcut=QKeySequence.StandardKey.Delete)
        quit_action = QAction("&Quit", self, shortcut=QKeySequence.StandardKey.Quit)
        for a in (self.add_action, self.open_action, self.close_action, self.edit_action, self.delete_action):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(quit_action)
        quit_action.triggered.connect(self.close)
        self.guide_action = QAction("&User guide", self, shortcut=QKeySequence.StandardKey.HelpContents)
        self.menuBar().addMenu("&Help").addAction(self.guide_action)
        self.guide_action.triggered.connect(lambda: self.presenter.on_show_guide())

        self.add_action.triggered.connect(lambda: self.presenter.on_add_server())
        self.open_action.triggered.connect(lambda: self.presenter.on_open_server())
        self.close_action.triggered.connect(lambda: self.presenter.on_close_server())
        self.edit_action.triggered.connect(lambda: self.presenter.on_edit_server())
        self.delete_action.triggered.connect(lambda: self.presenter.on_delete_server())
        self.sidebar.currentItemChanged.connect(self._current_changed)
        self.sidebar.itemActivated.connect(self._activated)
        self.sidebar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sidebar.customContextMenuRequested.connect(self._context_menu)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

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
                for a in (self.open_action, self.close_action, self.edit_action, self.delete_action):
                    menu.addAction(a)
            else:
                menu.addAction(self.close_action)
        menu.exec(self.sidebar.viewport().mapToGlobal(pos))

    def _activated(self, item: QTreeWidgetItem, _col: int) -> None:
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
            item.setIcon(0, _swatch(r.color))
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
        if state != "connected":
            note = QTreeWidgetItem([("⟳ " + text) if state == "reconnecting" else text if state == "connecting"
                                    else f"✕ {text} (see the panel)"])
            note.setData(0, _KIND, "note")
            note.setData(0, _SERVER_ID, profile_id)
            note.setFlags(Qt.ItemFlag.ItemIsEnabled)
            note.setForeground(0, QColor({"connecting": "#9AA1B2", "reconnecting": "#F5B544"}.get(state, "#F97066")))
            item.addChild(note)
            item.setExpanded(True)

    def show_databases(self, profile_id: str, databases: list[tuple[int, int]], current: int) -> None:
        item = self._server_item(profile_id)
        if item is None:
            return
        cur = self.sidebar.currentItem()
        reselect = cur is not None and cur.parent() is item
        self.sidebar.blockSignals(True)
        self._clear_children(item)
        for db, keys in databases:
            child = QTreeWidgetItem([f"DB {db}   ·   {keys:,} keys"])
            child.setData(0, _ROLE, db)
            child.setData(0, _KIND, "db")
            child.setData(0, _SERVER_ID, profile_id)
            if db == current:
                f = QFont(child.font(0))
                f.setBold(True)
                child.setFont(0, f)
            item.addChild(child)
            if db == current and (reselect or cur is None or cur is item):
                self.sidebar.setCurrentItem(child)
        item.setExpanded(True)
        self.sidebar.blockSignals(False)

    def clear_databases(self, profile_id: str) -> None:
        item = self._server_item(profile_id)
        if item:
            self._clear_children(item)

    def confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.StandardButton.Yes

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


def _swatch(color: str) -> QIcon:
    pm = QPixmap(10, 28)
    pm.fill(QColor(color))
    return QIcon(pm)
