"""Qt view of the stream viewer. Only gets and sets widgets and forwards events to the presenter.

Stream data is untrusted, so it is only ever set as plain text.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QSplitter,
                               QStackedWidget, QVBoxLayout, QWidget)

from kelid.ui import theme
from kelid.ui.layout import style_combo
from kelid.ui.safe_text import plain_labels
from kelid.ui.stream_widgets import FieldDetail, button, data_table, fill_table

TABS = ("summary", "entries", "groups")
SHORT_HEIGHT = 300          # below this the entry list and the entry detail take turns


def _row(*widgets, stretch: QWidget | None = None) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(theme.GAP_S)
    for w in widgets:
        if w is None:
            lay.addStretch(1)
        else:
            lay.addWidget(w, 1 if w is stretch else 0)
    return lay


def _page(*items) -> QWidget:
    page = QWidget()
    lay = QVBoxLayout(page)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(theme.GAP_S)
    for item in items:
        if isinstance(item, QWidget):
            lay.addWidget(item, 1 if isinstance(item, (QSplitter, QStackedWidget)) or item.property("grow") else 0)
        else:
            lay.addLayout(item)
    return page


class StreamView(QWidget):
    def __init__(self):
        super().__init__()
        self.presenter = None
        self.setObjectName("streamView")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

        self.tab_buttons = {}
        for i, name in enumerate(TABS):
            b = button(name.capitalize(), "segBtn", f"{name.capitalize()} tab", checkable=True,
                       shortcut=f"Ctrl+{i + 1}")
            b.clicked.connect(lambda _=False, n=name: self.presenter.on_tab(n))
            self.tab_buttons[name] = b
        self.notice = QLabel(wordWrap=True, objectName="valueBanner")
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.hide()
        self.pages = QStackedWidget()
        for page in (self._summary_page(), self._entries_page(), self._groups_page()):
            self.pages.addWidget(page)

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(theme.GAP_S)
        self.add_btn = button("Add entry", "segBtn", "Add a stream entry (Ctrl+Shift+N)")
        self.add_btn.setToolTip("Add a stream entry (Ctrl+Shift+N)")
        self.add_btn.clicked.connect(lambda: self.presenter.on_add_entry())
        self.delete_btn = button("Delete", "segBtn", "Delete the selected entry (Ctrl+Delete)")
        self.delete_btn.setToolTip("Delete the selected entry (Ctrl+Delete)")
        self.delete_btn.clicked.connect(lambda: self.presenter.on_delete_entry())
        col.addLayout(_row(*self.tab_buttons.values(), None, self.add_btn, self.delete_btn))
        remove = QAction("Delete entry", self.entries)
        remove.triggered.connect(self.delete_btn.click)
        self.entries.addAction(remove)
        self.entries.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        for sequence, target in (("Ctrl+Shift+N", "add_btn"), ("Ctrl+Delete", "delete_btn"), ("Ctrl+Shift+A", "ack_btn")):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(getattr(self, target).click)
        col.addWidget(self.notice)
        col.addWidget(self.pages, 1)
        plain_labels(self)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    # ---- pages ----------------------------------------------------------------
    def _summary_page(self) -> QWidget:
        self.summary = data_table("Stream summary", ["", ""])
        self.summary.horizontalHeader().hide()
        self.summary.setProperty("grow", True)
        return _page(self.summary)

    def _entries_page(self) -> QWidget:
        self.start = QLineEdit(objectName="filterEdit")
        self.start.setPlaceholderText("From (UTC or ID)")
        self.start.setAccessibleName("From time or ID")
        self.end = QLineEdit(objectName="filterEdit")
        self.end.setPlaceholderText("To")
        self.end.setAccessibleName("To time or ID")
        apply_range = lambda: self.presenter.on_apply_range(self.start.text(), self.end.text())
        self.start.returnPressed.connect(apply_range)
        self.end.returnPressed.connect(apply_range)
        apply = button("Apply", "segBtn", "Apply time range")
        apply.clicked.connect(apply_range)
        clear = button("Clear", "segBtn", "Clear time range")
        clear.clicked.connect(lambda: self.presenter.on_clear_range())
        self.dates = button("Dates", "segBtn", "Show IDs as UTC date and time", checkable=True)
        self.dates.toggled.connect(lambda on: self.presenter.on_dates_toggled(on))

        self.entries = data_table("Stream entries", ["ID", "Fields", "Preview"])
        self.entries.currentCellChanged.connect(
            lambda row, *_: self.presenter.on_entry_selected(row) if row >= 0 else None)
        self.detail = FieldDetail("entries")
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.addWidget(self.entries)
        self.split.addWidget(self.detail)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(theme.HANDLE_W)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        self.split.setSizes([300, 200])

        self.left = QLabel(objectName="muted")
        self.filter = QLineEdit(objectName="filterEdit")
        self.filter.setPlaceholderText("Filter this page")
        self.filter.setAccessibleName("Filter the loaded entries")
        self.filter.setClearButtonEnabled(True)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(150)
        self._filter_timer.timeout.connect(lambda: self.presenter.on_filter_changed(self.filter.text()))
        self.filter.textChanged.connect(lambda _t: self._filter_timer.start())
        self.newest = button("Newest", "pageBtn", "Newest entries")
        self.newest.clicked.connect(lambda: self.presenter.on_newest())
        self.newer = button("Newer", "pageBtn", "Newer entries", shortcut="Alt+Left")
        self.newer.clicked.connect(lambda: self.presenter.on_newer())
        self.older = button("Older", "pageBtn", "Older entries", shortcut="Alt+Right")
        self.older.clicked.connect(lambda: self.presenter.on_older())

        self._short = False
        self._detail_open = False
        self.entries.activated.connect(lambda _i: self._open_detail(True))
        back = QShortcut(QKeySequence("Alt+Up"), self)
        back.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        back.activated.connect(self._go_up)
        range_row = QWidget()                     # hidden with the count line when the panel is very short
        range_row.setLayout(_row(self.start, self.end, apply, clear, self.dates))
        self.compact_hidden = [range_row, self.left]
        return _page(range_row, self.split, self.left,
                     _row(self.filter, self.newest, self.newer, self.older, stretch=self.filter))

    def _groups_page(self) -> QWidget:
        self.groups = data_table("Consumer groups", ["Name", "Consumers", "Pending", "Last delivered", "Lag"])
        self.groups.activated.connect(lambda i: self.presenter.on_group_activated(i.row()))
        self.groups.setProperty("grow", True)
        self.groups_note = QLabel(objectName="muted")
        self.group_list = _page(self.groups, self.groups_note)

        back = button("‹ Groups", "segBtn", "Back to the group list")
        back.clicked.connect(lambda: self.presenter.on_back())
        self.group_name = QLabel(objectName="valueName")
        self.group_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.group_tabs = {}
        for name in ("consumers", "pending"):
            b = button(name.capitalize(), "segBtn", f"{name.capitalize()} of this group", checkable=True)
            b.clicked.connect(lambda _=False, n=name: self.presenter.on_group_tab(n))
            self.group_tabs[name] = b

        self.consumers = data_table("Consumers", ["Name", "Pending", "Idle", "Inactive"])
        self.consumers.activated.connect(lambda i: self.presenter.on_consumer_activated(i.row()))
        self.consumers.setProperty("grow", True)
        self.consumers_note = QLabel(objectName="muted")
        self.consumers_page = _page(self.consumers, self.consumers_note)

        self.pending_summary = QLabel(objectName="muted", wordWrap=True)
        self.consumer_box = style_combo(QComboBox())
        self.consumer_box.setAccessibleName("Consumer filter")
        self.consumer_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.consumer_box.setMinimumContentsLength(8)
        self.idle = QLineEdit(objectName="filterEdit")
        self.idle.setPlaceholderText("Idle ≥ seconds")
        self.idle.setAccessibleName("Minimum idle time in seconds")
        apply = button("Apply", "segBtn", "Apply pending filters")
        filters = lambda: self.presenter.on_pending_apply(self.consumer_box.currentIndex(), self.idle.text())
        apply.clicked.connect(filters)
        self.idle.returnPressed.connect(filters)
        self.pending = data_table("Pending entries", ["ID", "Consumer", "Idle", "Deliveries"])
        self.pending.currentCellChanged.connect(
            lambda row, *_: self.presenter.on_pending_selected(row) if row >= 0 else None)
        self.pending.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.pending.itemSelectionChanged.connect(lambda: self.presenter.on_pending_marked(
            sorted({i.row() for i in self.pending.selectedIndexes()})))
        self.ack_btn = button("Acknowledge", "pageBtn", "Acknowledge the selected entries (Ctrl+Shift+A)")
        self.ack_btn.setToolTip("Acknowledge the selected entries (Ctrl+Shift+A)")
        self.ack_btn.clicked.connect(lambda: self.presenter.on_acknowledge())
        self.pending_detail = FieldDetail("pending")
        pending_split = QSplitter(Qt.Orientation.Vertical)
        pending_split.addWidget(self.pending)
        pending_split.addWidget(self.pending_detail)
        pending_split.setChildrenCollapsible(False)
        pending_split.setHandleWidth(theme.HANDLE_W)
        pending_split.setSizes([300, 200])
        self.pending_left = QLabel(objectName="muted")
        self.pending_prev = button("Previous", "pageBtn", "Previous pending page", shortcut="Alt+Left")
        self.pending_prev.clicked.connect(lambda: self.presenter.on_pending_prev())
        self.pending_next = button("Next", "pageBtn", "Next pending page", shortcut="Alt+Right")
        self.pending_next.clicked.connect(lambda: self.presenter.on_pending_next())
        self.pending_page = _page(self.pending_summary,
                                  _row(self.consumer_box, self.idle, apply, stretch=self.consumer_box), pending_split,
                                  _row(self.pending_left, self.ack_btn, self.pending_prev, self.pending_next,
                                       stretch=self.pending_left))
        self.group_pages = QStackedWidget()
        self.group_pages.addWidget(self.consumers_page)
        self.group_pages.addWidget(self.pending_page)
        self.group_detail = _page(_row(back, self.group_name, *self.group_tabs.values(), stretch=self.group_name),
                                  self.group_pages)
        self.group_stack = QStackedWidget()
        self.group_stack.addWidget(self.group_list)
        self.group_stack.addWidget(self.group_detail)
        self.group_stack.setProperty("grow", True)
        for d in (self.detail, self.pending_detail):
            d.on_field = lambda where, row: self.presenter.on_field_selected(where, row)
            d.on_mode = lambda where, mode: self.presenter.on_mode_changed(where, mode)
        return _page(self.group_stack)

    # ---- short panels: list or detail, not both ----------------------------------------------
    def _open_detail(self, on: bool) -> None:
        self._detail_open = on
        self._apply_height()

    def _go_up(self) -> None:
        if self.pages.currentIndex() == TABS.index("groups") and self.group_stack.currentWidget() is self.group_detail:
            self.presenter.on_back()
        else:
            self._open_detail(False)

    def _apply_height(self) -> None:
        for w in self.compact_hidden:
            w.setVisible(not self._short)
        self.detail.setVisible(not self._short or self._detail_open)
        self.entries.setVisible(not self._short or not self._detail_open)
        self.pending_detail.setVisible(not self._short)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._short = self.height() < SHORT_HEIGHT
        self._apply_height()

    # ---- view API used by the presenter ----------------------------------------------------
    def set_tab(self, name: str) -> None:
        for n, b in self.tab_buttons.items():
            b.setChecked(n == name)
        self.pages.setCurrentIndex(TABS.index(name))

    def set_write_actions(self, add: bool, delete_shown: bool, delete: bool, marked: int) -> None:
        self.add_btn.setEnabled(add)
        self.delete_btn.setVisible(delete_shown)
        self.delete_btn.setEnabled(delete)
        self.ack_btn.setText(f"Acknowledge ({marked:,})" if marked else "Acknowledge")
        self.ack_btn.setEnabled(marked > 0)

    def set_notice(self, text: str) -> None:
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def show_entries(self, rows: list[list[str]], raw_ids: list[str]) -> None:
        fill_table(self.entries, rows, raw_ids)
        self._open_detail(False)

    def select_entry(self, row: int) -> None:
        self.entries.blockSignals(True)
        self.entries.setCurrentCell(row, 0)
        self.entries.blockSignals(False)

    def set_entries_footer(self, left: str, newest: bool, newer: bool, older: bool) -> None:
        self.left.setText(left)
        self.newest.setEnabled(newest)
        self.newer.setEnabled(newer)
        self.older.setEnabled(older)

    def set_range(self, start: str, end: str) -> None:
        self.start.setText(start)
        self.end.setText(end)

    def set_filter_text(self, text: str) -> None:
        self._filter_timer.stop()
        self.filter.blockSignals(True)
        self.filter.setText(text)
        self.filter.blockSignals(False)

    def set_dates(self, on: bool) -> None:
        self.dates.blockSignals(True)
        self.dates.setChecked(on)
        self.dates.blockSignals(False)

    def _detail_of(self, where: str) -> FieldDetail:
        return self.detail if where == "entries" else self.pending_detail

    def show_fields(self, where: str, rows: list[list[str]], note: str) -> None:
        self._detail_of(where).show_fields(rows, note)

    def show_value(self, where: str, text: str, mode: str) -> None:
        self._detail_of(where).show_value(text, mode)

    def show_summary(self, rows: list[list[str]]) -> None:
        fill_table(self.summary, rows)

    def show_groups(self, rows: list[list[str]], note: str) -> None:
        fill_table(self.groups, rows)
        self.groups_note.setText(note)

    def show_group(self, name: str) -> None:
        self.group_name.setText(name)
        self.group_stack.setCurrentWidget(self.group_detail if name else self.group_list)

    def set_group_tab(self, name: str) -> None:
        for n, b in self.group_tabs.items():
            b.setChecked(n == name)
        self.group_pages.setCurrentWidget(self.consumers_page if name == "consumers" else self.pending_page)

    def show_consumers(self, rows: list[list[str]], note: str) -> None:
        fill_table(self.consumers, rows)
        self.consumers_note.setText(note)

    def set_pending_filters(self, summary: str, consumers: list[str], selected: int, idle: str,
                            idle_enabled: bool, idle_tip: str) -> None:
        self.pending_summary.setText(summary)
        self.consumer_box.clear()
        self.consumer_box.addItems(consumers)
        self.consumer_box.setCurrentIndex(selected)
        self.idle.setText(idle)
        self.idle.setEnabled(idle_enabled)
        self.idle.setToolTip(idle_tip)

    def show_pending(self, rows: list[list[str]], left: str, can_prev: bool, can_next: bool) -> None:
        fill_table(self.pending, rows)
        self.pending_left.setText(left)
        self.pending_prev.setEnabled(can_prev)
        self.pending_next.setEnabled(can_next)
