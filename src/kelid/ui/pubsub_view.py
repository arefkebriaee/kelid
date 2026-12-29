"""Qt view for a server's Pub/Sub window. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QColor, QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (QFrame, QAbstractItemView, QApplication, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QPlainTextEdit, QPushButton, QSizePolicy, QSplitter, QTableView, QVBoxLayout,
                               QWidget)

from kelid.ui import theme
from kelid.ui.layout import style_combo

TICK_MS = 33
HEADERS = ("Time", "Channel", "Pattern", "Payload")
MODES = (("raw", "Raw"), ("text", "Text"), ("json", "JSON"), ("hex", "Hex"))


class _Model(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows: list = []
        self.cell = lambda m, c: ""

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return HEADERS[section]
            if role == Qt.ItemDataRole.ToolTipRole and section == 2:
                return "A message that matches several subscriptions appears once for each"
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        m = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return self.cell(m, index.column())
        if role == Qt.ItemDataRole.ForegroundRole and m.gap:
            return QColor("#F5B544")
        return None


def _quiet(label: QLabel) -> QLabel:
    """A label that never widens the window and never reads stored text as rich text."""
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    return label


def _button(text: str, tip: str, name: str = "", checkable: bool = False) -> QPushButton:
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    b.setToolTip(tip)
    b.setAccessibleName(text)
    b.setCheckable(checkable)
    b.setAutoDefault(False)
    return b


def _field(placeholder: str, name: str, object_name: str) -> QLineEdit:
    edit = QLineEdit()
    edit.setObjectName(object_name)
    edit.setPlaceholderText(placeholder)
    edit.setAccessibleName(name)
    return edit


def _combo(name: str) -> QComboBox:
    c = QComboBox()
    c.setAccessibleName(name)
    c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    c.setMinimumContentsLength(8)
    style_combo(c)
    return c


class PubSubView(QWidget):
    def __init__(self):
        super().__init__()
        self.presenter = None
        self._applying = False
        self.setMinimumSize(*theme.MIN_PUBSUB_WINDOW)
        self.resize(960, 640)
        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        mono.setPointSizeF(10)

        self.pill = QLabel(objectName="envPill")
        self.title = _quiet(QLabel())
        self.received = QLabel(objectName="muted")
        self.dropped = QLabel(objectName="muted")
        self.kind = _combo("Subscribe to")
        self.kind.addItems(["Channel", "Pattern"])
        self.name = _field("Channel name", "Channel or pattern", "shortEdit")
        self.name.setToolTip('Use quotes to type escapes, as in redis-cli: "a\\xff"')
        self.subscribe_btn = _button("Subscribe", "Start receiving messages", "primary")
        self.pause_btn = _button("Pause", "Freeze the list; messages are still received (Ctrl+P)", "segBtn", True)
        self.clear_btn = _button("Clear", "Empty the list and reset the counts (Ctrl+Shift+K)")
        self.publish_btn = _button("Publish…", "Publish a message to a channel (Ctrl+M)")
        self.state = _quiet(QLabel(objectName="muted"))

        self.banner = QWidget(objectName="reconnectBanner")
        self.banner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.banner_text = _quiet(QLabel())
        self.banner_btn = _button("Resubscribe", "Connect again and subscribe to the same channels")
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(theme.GAP_M, theme.GAP_S // 2, theme.GAP_S // 2, theme.GAP_S // 2)
        bl.addWidget(self.banner_text, 1)
        bl.addWidget(self.banner_btn)

        self.subs = QListWidget()
        self.subs.setAccessibleName("Subscriptions")
        self.subs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)   # long names are cut; see the tooltip
        self.unsub_btn = _button("Unsubscribe", "Stop the selected subscription (Delete)")
        self.unsub_all_btn = _button("Unsubscribe all", "Stop every subscription")
        self.subs.setStyleSheet("background: transparent;")
        self.subs.setMinimumHeight(theme.ROW)
        left = QFrame(objectName="card")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(theme.GAP_S, theme.GAP_S, theme.GAP_S, theme.GAP_S)
        ll.addWidget(self.subs)

        self.channel_filter = _field("Filter channel", "Filter by channel", "filterEdit")
        self.pattern_filter = _combo("Filter by pattern")
        self.text_filter = _field("Filter text", "Filter by payload text", "filterEdit")
        filters = QHBoxLayout()
        filters.setSpacing(theme.GAP_S)
        filters.addWidget(self.channel_filter, 1)
        filters.addWidget(self.pattern_filter)
        filters.addWidget(self.text_filter, 1)

        self.overlay = _quiet(QLabel(objectName="muted"))
        self.overlay_btn = _button("Clear filters", "Show every message again")
        empty = QHBoxLayout()
        empty.addWidget(self.overlay, 1)
        empty.addWidget(self.overlay_btn)

        self.model = _Model()
        self.table = QTableView(objectName="pubsubTable")
        self.table.setModel(self.model)
        self.table.setAccessibleName("Messages")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        rows = self.table.verticalHeader()
        rows.setVisible(False)
        rows.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        rows.setMinimumSectionSize(theme.ROW)
        rows.setDefaultSectionSize(theme.ROW)
        head = self.table.horizontalHeader()
        head.setFixedHeight(theme.HEADER_H)
        head.setStretchLastSection(True)
        for i, width in enumerate((105, 120, 90)):
            self.table.setColumnWidth(i, width)
        self.table.setMinimumHeight(theme.HEADER_H + 3 * theme.ROW)

        self.meta = _quiet(QLabel(objectName="muted"))
        self.modes: dict[str, QPushButton] = {}
        bar = QHBoxLayout()
        bar.setSpacing(theme.GAP_S // 2)
        for i, (mode, label) in enumerate(MODES):
            b = _button(label, f"Show the payload as {label} (Alt+{i + 1})", "segBtn", True)
            b.clicked.connect(lambda _=False, m=mode: self.presenter.on_mode(m))
            QShortcut(QKeySequence(f"Alt+{i + 1}"), self, activated=b.click)
            self.modes[mode] = b
            bar.addWidget(b)
        bar.addStretch(1)
        self.copy_btn = _button("Copy", "Copy the payload as shown")
        bar.addWidget(self.copy_btn)
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setObjectName("valueEdit")
        self.text.setAccessibleName("Payload")
        self.text.setFont(mono)
        self.text.setMinimumHeight(theme.ROW)
        detail = self.detail = QWidget()
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(theme.GAP_S // 2)
        dl.addWidget(self.meta)
        dl.addLayout(bar)
        dl.addWidget(self.text, 1)
        self.text.setStyleSheet("min-height: 20px;")

        vsplit = QSplitter(Qt.Orientation.Vertical)
        vsplit.addWidget(self.table)
        vsplit.addWidget(detail)
        vsplit.setStretchFactor(0, 3)
        vsplit.setStretchFactor(1, 2)
        vsplit.setChildrenCollapsible(False)
        vsplit.setHandleWidth(theme.HANDLE_W)
        right = QFrame(objectName="card")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(theme.GAP_S, theme.GAP_S, theme.GAP_S, theme.GAP_S)
        rl.setSpacing(theme.GAP_S)
        rl.addLayout(filters)
        rl.addLayout(empty)
        rl.addWidget(vsplit, 1)

        hsplit = QSplitter(Qt.Orientation.Horizontal)
        hsplit.addWidget(left)
        hsplit.addWidget(right)
        hsplit.setStretchFactor(1, 1)
        hsplit.setSizes([220, 700])
        hsplit.setChildrenCollapsible(False)
        hsplit.setHandleWidth(theme.HANDLE_W)

        top = QHBoxLayout()
        top.setSpacing(theme.GAP_S)
        top.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.title, 1)
        top.addWidget(self.received)
        top.addWidget(self.dropped)
        row = QHBoxLayout()
        row.setSpacing(theme.GAP_S)
        row.addWidget(self.kind)
        row.addWidget(self.name, 1)
        row.addWidget(self.subscribe_btn)
        detail.setVisible(False)                                    # appears when a message is selected
        self.footer = _quiet(QLabel(objectName="muted"))
        self.footer.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        bottom = QHBoxLayout()
        bottom.setSpacing(theme.GAP_S)
        bottom.addWidget(self.unsub_btn)
        bottom.addWidget(self.unsub_all_btn)
        bottom.addSpacing(theme.GAP_S)
        bottom.addWidget(self.state, 1)
        bottom.addWidget(self.footer, 1)
        bottom.addWidget(self.pause_btn)
        bottom.addWidget(self.clear_btn)
        bottom.addWidget(self.publish_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL)
        lay.setSpacing(theme.GAP_S)
        lay.addLayout(top)
        lay.addLayout(row)
        lay.addWidget(self.banner)
        lay.addWidget(hsplit, 1)
        lay.addLayout(bottom)

        self.subscribe_btn.clicked.connect(self._submit)
        self.name.returnPressed.connect(self._submit)
        self.publish_btn.clicked.connect(lambda: self.presenter.on_publish())
        self.kind.currentIndexChanged.connect(
            lambda i: self.name.setPlaceholderText("Pattern, e.g. user:*" if i else "Channel name"))
        self.pause_btn.toggled.connect(lambda on: self.presenter.on_pause_toggled(on))
        self.clear_btn.clicked.connect(lambda: self.presenter.on_clear())
        self.banner_btn.clicked.connect(lambda: self.presenter.on_banner_action())
        self.subs.currentRowChanged.connect(lambda i: self.presenter.on_sub_selected(i))
        self.unsub_btn.clicked.connect(lambda: self.presenter.on_unsubscribe())
        self.unsub_all_btn.clicked.connect(lambda: self.presenter.on_unsubscribe_all())
        self.channel_filter.textChanged.connect(lambda _: self._filters_changed())
        self.text_filter.textChanged.connect(lambda _: self._filters_changed())
        self.pattern_filter.currentIndexChanged.connect(lambda _: self._filters_changed())
        self.overlay_btn.clicked.connect(lambda: self.presenter.on_clear_filters())
        self.copy_btn.clicked.connect(lambda: self.presenter.on_copy())
        self.table.selectionModel().currentRowChanged.connect(self._row_changed)
        self.table.clicked.connect(lambda index: self.presenter.on_row_selected(index.row()))

        def key(sequence: str, run, parent=self, context=Qt.ShortcutContext.WindowShortcut) -> None:
            QShortcut(QKeySequence(sequence), parent, activated=run, context=context)

        key("Ctrl+L", self.name.setFocus)
        key("Ctrl+F", self.text_filter.setFocus)
        key("Ctrl+P", self.pause_btn.toggle)
        key("Ctrl+Shift+K", self.clear_btn.click)
        key("Ctrl+M", self.publish_btn.click)
        key("Ctrl+W", self.close)
        key("Ctrl+End", self.table.scrollToBottom)
        key("Delete", self.unsub_btn.click, self.subs, Qt.ShortcutContext.WidgetShortcut)

        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(lambda: self.presenter.on_tick())

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter
        self.timer.start()

    def _submit(self) -> None:
        self.presenter.on_subscribe(self.kind.currentIndex(), self.name.text())

    def _filters_changed(self) -> None:
        if self.presenter is not None:
            self.presenter.on_filters_changed(self.channel_filter.text(), self.pattern_filter.currentIndex(),
                                              self.text_filter.text())

    def _row_changed(self, current, _previous) -> None:
        if not self._applying and current.isValid():
            self.presenter.on_row_selected(current.row())

    def closeEvent(self, e) -> None:
        if self.presenter is not None:
            self.presenter.on_closed()
        super().closeEvent(e)

    # ---- view API used by the presenter
    def stop_timer(self) -> None:
        self.timer.stop()

    def set_identity(self, title: str, env: str, color: str) -> None:
        self.setWindowTitle(title)
        self.title.setText(title)
        self.pill.setText(env.upper())
        self.pill.setStyleSheet(f"background: {color};")

    def set_row_formatter(self, cell) -> None:
        self.model.cell = cell

    def set_state(self, text: str, kind: str) -> None:
        name = {"muted": "muted", "warn": "warnText", "error": "errText"}[kind]
        if self.state.objectName() != name:
            self.state.setObjectName(name)
            self.state.style().unpolish(self.state)
            self.state.style().polish(self.state)
        self.state.setText(text)
        self.state.setToolTip(text)

    def set_counts(self, received: str, dropped: str, dropping: bool) -> None:
        self.received.setText(received)
        self.dropped.setText(dropped)
        self.dropped.setStyleSheet("color: #F5B544; font-weight: 600;" if dropping else "")

    def show_subscriptions(self, labels: list[str], selected: int) -> None:
        self.subs.blockSignals(True)
        self.subs.clear()
        self.subs.addItems(labels)
        for i, label in enumerate(labels):
            self.subs.item(i).setToolTip(label)
        self.subs.setCurrentRow(selected)
        self.subs.blockSignals(False)

    def set_unsubscribe_enabled(self, one: bool, every: bool) -> None:
        self.unsub_btn.setEnabled(one)
        self.unsub_all_btn.setEnabled(every)

    def set_pattern_choices(self, labels: list[str], current: int) -> None:
        self.pattern_filter.blockSignals(True)
        self.pattern_filter.clear()
        self.pattern_filter.addItems(labels)
        self.pattern_filter.setCurrentIndex(current)
        self.pattern_filter.blockSignals(False)

    def apply_rows(self, removed: int, added: list) -> None:
        bar, model = self.table.verticalScrollBar(), self.model
        follow = bar.value() >= bar.maximum() and not self.table.selectionModel().hasSelection()
        position = bar.value()
        self._applying = True
        if removed:
            current = self.table.currentIndex()
            if current.isValid() and current.row() < removed:
                self.table.selectionModel().clear()
            model.beginRemoveRows(QModelIndex(), 0, removed - 1)
            del model.rows[:removed]
            model.endRemoveRows()
        if added:
            first = len(model.rows)
            model.beginInsertRows(QModelIndex(), first, first + len(added) - 1)
            model.rows.extend(added)
            model.endInsertRows()
        self._applying = False
        if follow:
            self.table.scrollToBottom()
        elif removed:
            bar.setValue(max(position - removed, 0))        # keep the same messages under the eyes

    def reset_rows(self, rows: list) -> None:
        self._applying = True
        self.model.beginResetModel()
        self.model.rows = list(rows)
        self.model.endResetModel()
        self._applying = False
        self.table.scrollToBottom()

    def set_overlay(self, text: str, can_clear_filters: bool) -> None:
        self.overlay.setText(text)
        self.overlay.setVisible(bool(text))
        self.overlay_btn.setVisible(can_clear_filters)

    def set_footer(self, text: str) -> None:
        self.footer.setText(text)
        self.footer.setToolTip(text)

    def set_banner(self, text: str, action: str) -> None:
        self.banner_text.setText(text)
        self.banner_text.setToolTip(text)
        self.banner_btn.setText(action)
        self.banner_btn.setVisible(bool(action))
        self.banner.setVisible(bool(text))

    def set_publish_available(self, on: bool) -> None:
        self.publish_btn.setVisible(on)

    def set_paused(self, paused: bool) -> None:
        self.pause_btn.blockSignals(True)
        self.pause_btn.setChecked(paused)
        self.pause_btn.blockSignals(False)
        self.pause_btn.setText("Resume" if paused else "Pause")

    def show_detail(self, meta: str, text: str, mode: str) -> None:
        if mode and self.detail.isHidden():          # opening it shortens the table: keep the clicked row in sight
            QTimer.singleShot(0, lambda: self.table.scrollTo(self.table.currentIndex()))
        self.detail.setVisible(bool(mode))
        self.meta.setText(meta or "Select a message to read it")
        self.meta.setToolTip(meta)
        if self.text.toPlainText() != text:
            self.text.setPlainText(text)          # plain text only: published bytes are untrusted
        for m, b in self.modes.items():
            b.setChecked(m == mode)
            b.setEnabled(bool(mode))
        self.copy_btn.setEnabled(bool(mode))

    def clear_name_input(self) -> None:
        self.name.clear()

    def clear_filter_inputs(self) -> None:
        for widget in (self.channel_filter, self.text_filter, self.pattern_filter):
            widget.blockSignals(True)
        self.channel_filter.clear()
        self.text_filter.clear()
        self.pattern_filter.setCurrentIndex(0)
        for widget in (self.channel_filter, self.text_filter, self.pattern_filter):
            widget.blockSignals(False)

    def copy_text(self, text: str) -> None:
        QApplication.clipboard().setText(text)
