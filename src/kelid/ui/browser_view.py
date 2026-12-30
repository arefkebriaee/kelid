"""Qt view of a server's key browser panel (embedded in the main window). Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QComboBox, QFrame, QMenu, QHBoxLayout, QLabel, QLineEdit, QPushButton, QProgressBar, QSizePolicy, QSplitter,
                               QStackedWidget, QVBoxLayout, QWidget)

import html

from kelid.ui.keytree.tree import TYPES, TreeStyle
from kelid.ui.command_log_view import CommandLogView
from kelid.ui.keytree.widget import KeyTreeWidget
from kelid.ui.safe_text import plain_labels
from kelid.ui import theme
from kelid.ui.layout import card, style_combo
from kelid.ui.value_panel_view import ValuePanelView


class BrowserView(QWidget):
    def __init__(self):
        super().__init__()
        self.presenter = None
        self._scan_tip = ""

        self.stripe = QFrame()
        self.stripe.setFixedHeight(4)
        self.pill = QLabel(objectName="envPill")
        self.server = QLabel()
        self.state = QLabel(objectName="muted")
        self.stale = QLabel(objectName="staleChip")
        self.stale.hide()
        self.scan_bar = QProgressBar(objectName="scanBar")
        self.scan_bar.setTextVisible(False)
        self.scan_bar.setFixedSize(110, 6)
        self.scan_bar.setAccessibleName("Scan progress")
        self.scan_bar.hide()
        self.pattern = QLineEdit(placeholderText="Match pattern, e.g. user:*  (Enter to scan)", objectName="patternEdit")
        self.pattern.setClearButtonEnabled(True)
        self.scan_btn = QPushButton("Scan", objectName="primary")
        self.stop_btn = QPushButton("Stop")
        self.sort_combo = style_combo(QComboBox(objectName="sortCombo"))
        self.sort_combo.addItem("By name", "alpha")
        self.sort_combo.addItem("By type", "type")
        self.sort_combo.setAccessibleName("Sort keys")
        self.sort_label = QLabel("Sort", objectName="muted")
        self.sort_label.setBuddy(self.sort_combo)
        self.flat_btn = QPushButton("Flat", objectName="segBtn", checkable=True)
        self.flat_btn.setAccessibleName("Flat list")
        self.flat_btn.setToolTip("Show keys as a flat list, without folders")
        self.chip_bar = QWidget(objectName="typeChipBar")
        chips = QHBoxLayout(self.chip_bar)
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(theme.GAP_S)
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
        top.setSpacing(theme.GAP_S)
        top.addWidget(self.pill)
        top.addWidget(self.server)
        top.addStretch(1)
        top.addWidget(self.stale)
        top.addWidget(self.state)
        bar = QHBoxLayout()
        bar.setSpacing(theme.GAP_S)
        bar.addWidget(self.pattern, 1)
        bar.addWidget(self.sort_label)
        bar.addWidget(self.sort_combo)
        bar.addWidget(self.flat_btn)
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

        self.value_panel = ValuePanelView()
        value_box = self.value_panel

        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(theme.MARGIN_PANEL, theme.GAP_M, theme.MARGIN_PANEL, theme.GAP_M)
        col.setSpacing(theme.GAP_S)
        col.addLayout(top)
        col.addWidget(self.warn)
        self.banner_text = QLabel(wordWrap=True)
        self.banner_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.banner_retry = QPushButton("Retry now")
        self.banner_retry.setToolTip("Retry now (F5)")
        self.banner_retry.clicked.connect(lambda: self.presenter.on_retry_now_clicked())
        self.banner_stop = QPushButton("Stop")
        self.banner_stop.clicked.connect(lambda: self.presenter.on_stop_reconnect_clicked())
        brow = QHBoxLayout()
        brow.setContentsMargins(theme.GAP_M, theme.GAP_S, theme.GAP_M, theme.GAP_S)
        brow.setSpacing(theme.GAP_S)
        brow.addWidget(self.banner_text, 1)
        brow.addWidget(self.banner_retry)
        brow.addWidget(self.banner_stop)
        self.banner = QWidget(objectName="reconnectBanner")
        self.banner.setLayout(brow)
        self.banner.hide()
        col.addWidget(self.banner)
        col.addLayout(bar)
        col.addWidget(self.chip_bar)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.scan_caption = QLabel(objectName="scanCaption")
        left = QWidget()
        lcol = QVBoxLayout(left)
        lcol.setContentsMargins(0, 0, 0, 0)
        lcol.setSpacing(0)
        self.keys_card = card(self.stack)
        lcol.addWidget(self.keys_card, 1)
        lcol.addWidget(self.scan_caption)
        self.split.addWidget(left)
        self.split.addWidget(value_box)
        self.split.setStretchFactor(0, 2)
        self.split.setStretchFactor(1, 3)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(theme.HANDLE_W)
        self.split.setSizes([520, 760])
        left.setMinimumSize(theme.MIN_KEYS_W, theme.MIN_KEYS_H)
        value_box.setObjectName("valuebox")
        col.addWidget(self.split, 1)
        self.log_view = CommandLogView()
        self.info_label = QLabel()
        self.progress_label = QLabel()
        self.notice = QLabel(objectName="notice")
        self.notice.setAccessibleName("Refresh result")
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.setInterval(5000)
        self._notice_timer.timeout.connect(lambda: self.notice.clear())
        self.selected_label = QLabel()
        self.selected_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        foot = QHBoxLayout()
        foot.setContentsMargins(theme.MARGIN_PANEL, theme.GAP_S, theme.MARGIN_PANEL, theme.GAP_S)
        foot.setSpacing(theme.GAP_L)
        for lab in (self.info_label, self.progress_label, self.selected_label):   # long text is clipped, never the controls
            lab.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            lab.setMinimumWidth(0)
        foot.addWidget(self.info_label)
        foot.addWidget(self.progress_label)
        foot.addWidget(self.scan_bar)
        foot.addWidget(self.notice)
        foot.addStretch(1)
        self.log_btn = QPushButton("Command log")
        self.log_btn.setObjectName("segBtn")
        self.log_btn.setAccessibleName("Command log")
        self.log_btn.setToolTip("Show the commands Kelid sent to this server (Ctrl+Shift+L)")
        self.log_view.toggle_button = self.log_btn
        self.log_btn.clicked.connect(lambda: self.log_view.presenter.on_toggle())
        self.log_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.console_btn = QPushButton("Console")
        self.console_btn.setObjectName("segBtn")
        self.console_btn.setAccessibleName("Console")
        self.console_btn.setToolTip("Run commands on this server, like redis-cli")
        self.console_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.console_btn.clicked.connect(lambda: self.presenter.on_console_clicked())
        self.pubsub_btn = QPushButton("Pub/Sub")
        self.pubsub_btn.setObjectName("segBtn")
        self.pubsub_btn.setAccessibleName("Pub/Sub")
        self.pubsub_btn.setToolTip("Subscribe to channels and watch messages")
        self.pubsub_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.pubsub_btn.clicked.connect(lambda: self.presenter.on_pubsub_clicked())
        self.new_btn = QPushButton("New key")
        self.new_btn.setObjectName("segBtn")
        self.new_btn.setAccessibleName("New key")
        self.new_btn.setToolTip("Create a string key")
        self.new_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.new_btn.clicked.connect(lambda: self.presenter.on_new_key())
        self.key_btn = QPushButton("Key actions")
        self.key_btn.setObjectName("segBtn")
        self.key_btn.setAccessibleName("Key actions")
        self.key_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        menu = QMenu(self.key_btn)
        self._key_acts = [menu.addAction(label, lambda op=op: self.presenter.on_key_op(op))
                          for label, op in (("Rename…", "rename"), ("Duplicate…", "duplicate"), ("Set expiry…", "ttl"),
                                            ("Delete key…", "delete"))]
        menu.addSeparator()
        self._bulk_act = menu.addAction("Delete keys by pattern…", lambda: self.presenter.on_bulk_delete())
        self._key_on = self._bulk_on = False
        self.key_btn.setMenu(menu)
        foot.addWidget(self.selected_label)
        foot.addWidget(self.key_btn)
        foot.addWidget(self.new_btn)
        foot.addWidget(self.console_btn)
        foot.addWidget(self.pubsub_btn)
        foot.addWidget(self.log_btn)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.stripe)
        self.vsplit = QSplitter(Qt.Orientation.Vertical)
        self.vsplit.addWidget(body)
        self.vsplit.addWidget(self.log_view)
        self.vsplit.setChildrenCollapsible(False)
        self.vsplit.setHandleWidth(theme.HANDLE_W)
        self.vsplit.setStretchFactor(0, 3)
        self.vsplit.setStretchFactor(1, 1)
        self.vsplit.setSizes([440, 220])
        outer.addWidget(self.vsplit, 1)
        statusbar = QWidget(objectName="statusbar")
        statusbar.setMinimumHeight(theme.STATUSBAR_H)
        statusbar.setLayout(foot)
        outer.addWidget(statusbar)

        self.pattern.setToolTip("* any characters, ? one character, [ab] a set  ·  Esc clears  ·  Ctrl+F focuses")
        self.keys.setAccessibleName("Keys")
        self.pattern.setAccessibleName("Key pattern")
        for k in ("F5", "Ctrl+R"):                   # refresh the key list; "Retry now" while the reconnect banner is up
            QShortcut(QKeySequence(k), self, activated=lambda: self.presenter.on_refresh_key(self.pattern.text()))
        QShortcut(QKeySequence("Ctrl+F"), self, activated=lambda: (self.pattern.setFocus(), self.pattern.selectAll()))
        QShortcut(QKeySequence("Esc"), self.pattern, activated=self._escape_pattern,
                  context=Qt.ShortcutContext.WidgetShortcut)
        self.scan_btn.clicked.connect(lambda: self.presenter.on_scan_button(self.pattern.text()))
        self.pattern.returnPressed.connect(lambda: self.presenter.on_scan_clicked(self.pattern.text()))
        self.stop_btn.clicked.connect(lambda: self.presenter.on_stop_clicked())
        self.clear_btn.clicked.connect(lambda: self.presenter.on_empty_action())
        self.sort_combo.activated.connect(lambda i: self.presenter.on_sort_changed(self.sort_combo.itemData(i)))
        self.flat_btn.clicked.connect(lambda on: self.presenter.on_flat_toggled(on))
        self.retry_btn.clicked.connect(lambda: self.presenter.on_retry_clicked())
        self.keys.key_selected.connect(lambda k, t, ttl: self.presenter.on_key_selected(k, t, ttl))
        self.keys.key_reclicked.connect(lambda k: self.presenter.on_key_clicked(k))
        self.keys.folder_selected.connect(lambda n: self.presenter.on_folder_selected(n))
        plain_labels(self)
        self.server.setTextFormat(Qt.TextFormat.RichText)   # the only label with markup; its parts are escaped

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
        self.pill.setStyleSheet(f"background: {color};")
        self.server.setText(f"<b>{html.escape(name)}</b>  <span style='color:#9AA1B2'>{html.escape(address)}</span>")
        self.warn.setVisible(tls_unverified)

    def set_key_actions(self, enabled: bool, tip: str) -> None:
        self._key_on = enabled
        for a in self._key_acts:
            a.setEnabled(enabled)
        self._sync_key_button(tip)

    def set_bulk_action(self, enabled: bool) -> None:
        self._bulk_on = enabled
        self._bulk_act.setEnabled(enabled)
        self._sync_key_button("Not connected")

    def _sync_key_button(self, tip: str) -> None:
        self.key_btn.setEnabled(self._key_on or self._bulk_on)
        self.key_btn.setToolTip("Rename, duplicate, set the expiry of, or delete the open key; delete many keys by pattern"
                                if self._key_on else "Delete many keys by pattern, or select a key for more" if self._bulk_on else tip)

    def set_connection_state(self, state: str, text: str) -> None:
        glyph = {"connected": "●  ", "reconnecting": "⟳ ", "disconnected": "✕ "}.get(state, "")
        self.state.setText(glyph + text)
        self.state.setObjectName({"connected": "ok", "reconnecting": "warnText", "disconnected": "errText"}.get(state, "muted"))
        self.state.setStyle(self.state.style())
        if state in ("connecting", "connected", "failed"):
            self.stack.setCurrentIndex(1 if state == "failed" else 0)
            self.retry_btn.setVisible(state == "failed")

    def set_reconnect_banner(self, text: str, kind: str, can_retry: bool, can_stop: bool) -> None:
        self.banner.setVisible(bool(text))
        self.banner_text.setText(text)
        self.banner.setProperty("kind", kind or "warn")
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)
        self.banner_retry.setVisible(can_retry)
        self.banner_stop.setVisible(can_stop)
        self.banner_text.setAccessibleName("Connection status")

    def set_stale(self, stale: bool, since: str = "") -> None:
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        self.stale.setText(since)
        self.stale.setVisible(stale and bool(since))
        for w in (self.stack, self.value_panel):
            if stale:
                eff = QGraphicsOpacityEffect(w)
                eff.setOpacity(0.6)
                w.setGraphicsEffect(eff)
            else:
                w.setGraphicsEffect(None)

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

    def set_tree_style(self, separators: list[str], max_level: int, last_part_only: bool, flat: bool,
                       order: bool) -> None:
        self.flat_btn.setChecked(flat)
        self.keys.set_style(TreeStyle(tuple(s.encode("utf-8") for s in separators), max_level, last_part_only, flat), order)

    def set_value_font(self, family: str, size: int) -> None:
        self.value_panel.set_value_font(family, size)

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
        self.scan_bar.setVisible(scanning)
        if scanning and dbsize:
            self.scan_bar.setRange(0, dbsize)
            self.scan_bar.setValue(min(loaded, dbsize))
        elif scanning:
            self.scan_bar.setRange(0, 0)           # unknown total: indeterminate
        self.progress_label.setText(f"{head} {loaded:,} keys{total}" + (f"  -  {note}" if note else ""))

    def show_scan_error(self, text: str) -> None:
        self.progress_label.setText(text)

    def show_selected(self, text: str) -> None:
        self.selected_label.setText(text)

    def select_key(self, key: bytes, scroll: bool = True):
        return self.keys.select_key(key, scroll)

    def set_refresh_enabled(self, enabled: bool) -> None:
        self.scan_btn.setEnabled(enabled)
        if not enabled:
            self.scan_btn.setToolTip("Not available while scanning or disconnected")
        elif self._scan_tip:
            self.scan_btn.setToolTip(self._scan_tip)

    def set_scan_button(self, label: str, tip: str) -> None:
        self._scan_tip = tip
        self.scan_btn.setText(label)
        self.scan_btn.setToolTip(tip)
        self.scan_btn.setAccessibleName("Refresh key list" if label == "Refresh" else "Scan keys")

    def set_scan_caption(self, text: str, stale: bool, tip: str) -> None:
        self.scan_caption.setText(text)
        self.scan_caption.setToolTip(tip)
        self.scan_caption.setProperty("stale", stale)
        self.scan_caption.style().unpolish(self.scan_caption)
        self.scan_caption.style().polish(self.scan_caption)
        self.scan_caption.setAccessibleName(f"Key list freshness: {text}" if text else "Key list freshness")
        self.scan_caption.setAccessibleDescription("Key list is old" if stale else "")

    def begin_staging(self) -> None:
        self.keys.begin_staging()

    def stage_keys(self, keys: list[bytes], types: list[str], ttls: list[int]) -> None:
        self.keys.stage_keys(keys, types, ttls)

    def commit_staging(self, sort: str, types: list[str]):
        return self.keys.commit_staging(sort, types)

    def discard_staging(self) -> None:
        self.keys.discard_staging()

    def show_notice(self, text: str) -> None:
        self.notice.setText(text)
        self._notice_timer.start()
        try:                                       # tell screen readers: the text goes away after 5 s
            from PySide6.QtGui import QAccessible, QAccessibleEvent
            QAccessible.updateAccessibility(QAccessibleEvent(self.notice, QAccessible.Event.Alert))
        except Exception:
            pass
