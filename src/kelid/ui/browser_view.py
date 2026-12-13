"""Qt view of a server's key browser panel (embedded in the main window). Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QSplitter, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from kelid.ui.keytree.tree import TYPES
from kelid.ui.keytree.widget import KeyTreeWidget


class BrowserView(QWidget):
    def __init__(self):
        super().__init__()
        self.presenter = None

        self.stripe = QFrame()
        self.stripe.setFixedHeight(4)
        self.pill = QLabel()
        self.pill.setContentsMargins(10, 2, 10, 2)
        self.server = QLabel()
        self.state = QLabel(objectName="muted")
        self.pattern = QLineEdit(placeholderText="Match pattern, e.g. user:*  (Enter to scan)")
        self.pattern.setClearButtonEnabled(True)
        self.scan_btn = QPushButton("Scan", objectName="primary")
        self.stop_btn = QPushButton("Stop")
        self.sort_combo = QComboBox(objectName="sortCombo")
        self.sort_combo.addItem("Sort: Alphabetic", "alpha")
        self.sort_combo.addItem("Sort: By type", "type")
        self.sort_combo.setAccessibleName("Sort keys")
        self.chip_bar = QWidget(objectName="typeChipBar")
        chips = QHBoxLayout(self.chip_bar)
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(6)
        self.chips: dict[str, QPushButton] = {}
        for t in TYPES:
            c = QPushButton(t, objectName="typeChip", checkable=True)
            c.setProperty("typ", t)
            c.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            c.setCursor(Qt.CursorShape.PointingHandCursor)
            c.setAccessibleName(f"Filter {t} keys")
            c.setToolTip(f"Show only {t} keys (select several to combine; none selected shows every type)")
            c.toggled.connect(lambda on, t=t: self.presenter.on_type_toggled(t, on))
            self.chips[t] = c
            chips.addWidget(c)
        chips.addStretch(1)
        self.chip_bar.setVisible(False)
        self.warn = QLabel("TLS verification is off for this server", objectName="warn")

        top = QHBoxLayout()
        top.addWidget(self.pill)
        top.addWidget(self.server)
        top.addStretch(1)
        top.addWidget(self.state)
        bar = QHBoxLayout()
        bar.addWidget(self.pattern, 1)
        bar.addWidget(self.sort_combo)
        bar.addWidget(self.scan_btn)
        bar.addWidget(self.stop_btn)

        self.keys = KeyTreeWidget()
        self.error = QLabel(wordWrap=True, objectName="error")
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.retry_btn = QPushButton("Retry")
        err_box = QVBoxLayout()
        err_box.addStretch(1)
        err_box.addWidget(self.error, alignment=Qt.AlignmentFlag.AlignCenter)
        err_box.addWidget(self.retry_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        err_box.addStretch(1)
        err_page = QWidget()
        err_page.setLayout(err_box)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.keys)
        self.stack.addWidget(err_page)
        self.empty_label = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="muted", wordWrap=True)
        self.clear_btn = QPushButton("Clear pattern")
        empty_box = QVBoxLayout()
        empty_box.addStretch(1)
        empty_box.addWidget(self.empty_label)
        empty_box.addWidget(self.clear_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        empty_box.addStretch(1)
        empty_page = QWidget()
        empty_page.setLayout(empty_box)
        self.stack.addWidget(empty_page)

        # value viewer (bottom half)
        self.value_title = QLabel(objectName="muted")
        self.value_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.value_note = QLabel(objectName="muted")
        self.value_text = QPlainTextEdit(readOnly=True)
        self.value_text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.value_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.value_table = QTableWidget()
        self.value_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.value_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.value_table.verticalHeader().setVisible(False)
        self.value_table.horizontalHeader().setStretchLastSection(True)
        self.value_hint = QLabel("No key selected\nClick a key in the tree to read its value", alignment=Qt.AlignmentFlag.AlignCenter, objectName="muted")
        self.value_stack = QStackedWidget()
        for w in (self.value_hint, self.value_text, self.value_table):
            self.value_stack.addWidget(w)
        value_box = QWidget()
        vcol = QVBoxLayout(value_box)
        vcol.setContentsMargins(12, 6, 0, 0)
        vhead = QHBoxLayout()
        vhead.addWidget(self.value_title, 1)
        vhead.addWidget(self.value_note)
        vcol.addLayout(vhead)
        vcol.addWidget(self.value_stack, 1)
        self.value_title.setWordWrap(True)

        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(12, 8, 12, 0)
        col.addLayout(top)
        col.addWidget(self.warn)
        col.addLayout(bar)
        col.addWidget(self.chip_bar)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.addWidget(self.stack)
        self.split.addWidget(value_box)
        self.split.setStretchFactor(0, 2)
        self.split.setStretchFactor(1, 3)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(1)
        self.split.setSizes([520, 760])
        self.stack.setMinimumWidth(300)
        value_box.setMinimumWidth(320)
        value_box.setObjectName("valuebox")
        col.addWidget(self.split, 1)
        self.info_label = QLabel()
        self.progress_label = QLabel()
        self.selected_label = QLabel()
        ro = QLabel("READ-ONLY")
        ro.setObjectName("readonly")
        foot = QHBoxLayout()
        foot.setContentsMargins(12, 4, 12, 4)
        foot.setSpacing(16)
        foot.addWidget(ro)
        foot.addWidget(self.info_label)
        foot.addWidget(self.progress_label)
        foot.addStretch(1)
        foot.addWidget(self.selected_label)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.stripe)
        outer.addWidget(body, 1)
        statusbar = QWidget(objectName="statusbar")
        statusbar.setLayout(foot)
        outer.addWidget(statusbar)

        self.pattern.setToolTip("* any characters, ? one character, [ab] a set  ·  Esc clears  ·  Ctrl+F focuses")
        self.keys.setAccessibleName("Keys")
        self.pattern.setAccessibleName("Key pattern")
        QShortcut(QKeySequence("Ctrl+F"), self, activated=lambda: (self.pattern.setFocus(), self.pattern.selectAll()))
        QShortcut(QKeySequence("Esc"), self.pattern, activated=self._escape_pattern,
                  context=Qt.ShortcutContext.WidgetShortcut)
        self.scan_btn.clicked.connect(lambda: self.presenter.on_scan_clicked(self.pattern.text()))
        self.pattern.returnPressed.connect(lambda: self.presenter.on_scan_clicked(self.pattern.text()))
        self.stop_btn.clicked.connect(lambda: self.presenter.on_stop_clicked())
        self.clear_btn.clicked.connect(lambda: self.presenter.on_empty_action())
        self.sort_combo.activated.connect(lambda i: self.presenter.on_sort_changed(self.sort_combo.itemData(i)))
        self.retry_btn.clicked.connect(lambda: self.presenter.on_retry_clicked())
        self.keys.key_selected.connect(lambda k, t, ttl: self.presenter.on_key_selected(k, t, ttl))
        self.keys.folder_selected.connect(lambda n: self.presenter.on_folder_selected(n))

    def _escape_pattern(self) -> None:
        if self.pattern.text():
            self.pattern.clear()
        else:
            self.keys.setFocus()

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    # ---- view API used by the presenter -----------------------------------
    def set_identity(self, name: str, env: str, color: str, address: str, tls_unverified: bool) -> None:
        self.stripe.setStyleSheet(f"background: {color};")
        self.pill.setText(env.upper())
        self.pill.setStyleSheet(f"background: {color}; color: #FFFFFF; border-radius: 9px; font-weight: bold;")
        self.server.setText(f"<b>{name}</b>  <span style='color:#9AA1B2'>{address}</span>")
        self.warn.setVisible(tls_unverified)

    def set_connection_state(self, state: str, text: str) -> None:
        self.state.setText(("●  " if state == "connected" else "") + text)
        self.state.setObjectName("ok" if state == "connected" else "muted")
        self.state.setStyle(self.state.style())
        self.stack.setCurrentIndex(1 if state == "failed" else 0)
        self.retry_btn.setVisible(state == "failed")

    def show_connect_error(self, headline: str, detail: str) -> None:
        self.error.setText(f"{headline}\n\nServer said: {detail}")

    def set_server_info(self, text: str) -> None:
        self.info_label.setText(text)

    def set_controls(self, can_scan: bool, can_stop: bool) -> None:
        self.scan_btn.setEnabled(can_scan)
        self.pattern.setEnabled(can_scan)
        self.stop_btn.setEnabled(can_stop)

    def show_empty(self, text: str, clear_kind: str) -> None:
        self.empty_label.setText(text)
        self.clear_btn.setText("Show all types" if clear_kind == "types" else "Clear pattern")
        self.clear_btn.setVisible(bool(clear_kind))
        self.stack.setCurrentIndex(2)

    def show_tree(self) -> None:
        self.stack.setCurrentIndex(0)

    def set_sort_mode(self, mode: str) -> None:
        self.sort_combo.setCurrentIndex(self.sort_combo.findData(mode))

    def set_type_filters(self, active: list[str], counts: dict[str, int], visible: bool) -> None:
        self.chip_bar.setVisible(visible)
        for t, c in self.chips.items():
            n = counts.get(t, 0)
            c.blockSignals(True)
            c.setChecked(t in active)
            c.blockSignals(False)
            c.setText(f"{t}  {n:,}" if n else t)
            c.setEnabled(bool(n) or t in active)

    def apply_view(self, sort: str, types: list[str], order: bool) -> bool:
        return self.keys.apply_view(sort, types, order)

    def type_counts(self) -> dict[str, int]:
        return self.keys.type_counts()

    def shown_count(self) -> int:
        return self.keys.total_keys()

    def set_pattern(self, text: str) -> None:
        self.pattern.setText(text)

    def reset_keys(self) -> None:
        self.stack.setCurrentIndex(0)
        self.keys.clear_keys()
        self.selected_label.clear()
        self.progress_label.clear()

    def add_keys(self, keys: list[bytes], types: list[str], ttls: list[int]) -> None:
        self.keys.add_keys(keys, types, ttls)

    def finish_keys(self, sort: str, types: list[str]) -> bool:
        return self.keys.finish(sort, types)

    def show_progress(self, loaded: int, dbsize: int | None, scanning: bool, note: str) -> None:
        total = f" of ~{dbsize:,}" if dbsize is not None and not note else ""
        head = "Scanning" if scanning else "Loaded"
        self.progress_label.setText(f"{head} {loaded:,} keys{total}" + (f"  -  {note}" if note else ""))

    def show_scan_error(self, text: str) -> None:
        self.progress_label.setText(text)

    def show_selected(self, text: str) -> None:
        self.selected_label.setText(text)

    # ---- value viewer ----------------------------------------------------
    def clear_value(self) -> None:
        self.value_title.clear()
        self.value_note.clear()
        self.value_stack.setCurrentWidget(self.value_hint)
        self.value_hint.setText("No key selected\nClick a key in the tree to read its value")

    def show_value_loading(self, title: str) -> None:
        self.value_title.setText(title)
        self.value_note.clear()
        self.value_hint.setText("Loading…")
        self.value_stack.setCurrentWidget(self.value_hint)

    def show_text_value(self, title: str, text: str, note: str) -> None:
        self.value_title.setText(title)
        self.value_note.setText(note)
        self.value_text.setPlainText(text)
        self.value_stack.setCurrentWidget(self.value_text)

    def show_table_value(self, title: str, columns: list[str], rows: list[list[str]], note: str) -> None:
        self.value_title.setText(title)
        self.value_note.setText(note)
        t = self.value_table
        t.setUpdatesEnabled(False)
        t.clear()
        t.setColumnCount(len(columns))
        t.setHorizontalHeaderLabels(columns)
        t.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, cell in enumerate(row):
                t.setItem(r, c, QTableWidgetItem(cell))
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        t.resizeColumnToContents(0)
        t.setUpdatesEnabled(True)
        self.value_stack.setCurrentWidget(t)

    def show_value_error(self, title: str, text: str) -> None:
        self.value_title.setText(title)
        self.value_note.clear()
        self.value_hint.setText(text)
        self.value_stack.setCurrentWidget(self.value_hint)
