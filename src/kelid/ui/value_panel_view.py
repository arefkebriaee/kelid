"""Qt view of the value panel: header, mode toolbar, body (text / hex / table / message) and footer.

Only gets and sets widgets and forwards events to the presenter. Values are untrusted, so they are
only ever set as plain text (never HTML or Markdown).
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QFontDatabase, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMenu, QPlainTextEdit, QPushButton, QSizePolicy, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from kelid.domain.decoders import ENCODINGS
from kelid.ui import theme
from kelid.ui.layout import card, style_combo, style_table, value_font
from kelid.ui.safe_text import plain_labels, plain_tip
from kelid.ui.stream_view import StreamView

MODE_LABELS = {"raw": "Raw", "text": "Text", "hex": "Hex", "json": "JSON"}
MONO = ["JetBrains Mono", "DejaVu Sans Mono", "Menlo", "Consolas"]


class JsonHighlighter(QSyntaxHighlighter):
    """Colours JSON tokens of already-formatted text. Plain-text formats only (never HTML)."""
    RULES = [(re.compile(r'"(?:[^"\\]|\\.)*"(?=\s*:)'), "#7AA7FF", False),      # keys
             (re.compile(r'(?<=:\s)"(?:[^"\\]|\\.)*"|(?<=[\[,])\s*"(?:[^"\\]|\\.)*"|^\s*"(?:[^"\\]|\\.)*"$'),
              "#5FD38D", False),                                                          # strings
             (re.compile(r'(?<![\w"])-?\d[\d.eE+\-]*'), "#FF9E64", False),            # numbers
             (re.compile(r'\b(?:true|false)\b'), "#B79CFF", False),
             (re.compile(r'\bnull\b'), "#9AA1B2", True)]

    def __init__(self, doc):
        super().__init__(doc)
        self._fmt = []
        for rx, colour, italic in self.RULES:
            f = QTextCharFormat()
            f.setForeground(QColor(colour))
            f.setFontItalic(italic)
            self._fmt.append((rx, f))

    def highlightBlock(self, text: str) -> None:
        if len(text) > 20000:                  # keep very long lines cheap
            return
        for rx, f in self._fmt:
            for m in rx.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), f)


def _mono() -> QFont:
    f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    f.setFamilies(MONO + [f.family()])
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setPointSizeF(10.0)
    return f


class ValuePanelView(QWidget):
    def __init__(self):
        super().__init__()
        self.presenter = None
        self.setObjectName("valuebox")
        self.setMinimumSize(theme.MIN_VALUE_W, theme.MIN_VALUE_H)

        # header
        self.name_label = QLabel()
        self.name_label.setObjectName("valueName")
        self.name_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.type_label = QLabel()
        self.type_label.setObjectName("valueType")
        self.meta_label = QLabel(objectName="muted")
        self.meta_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)   # may shrink on narrow panels
        self.fresh = QLabel(objectName="freshLabel")
        head = QHBoxLayout()
        head.setSpacing(theme.GAP_S)
        head.addWidget(self.type_label)
        head.addWidget(self.name_label, 1)

        # toolbar
        self.mode_buttons: dict[str, QPushButton] = {}
        bar = QHBoxLayout()
        bar.setSpacing(theme.GAP_S // 2)
        bar.setContentsMargins(0, 0, 0, 0)
        for i, m in enumerate(("raw", "text", "hex", "json")):
            b = QPushButton(MODE_LABELS[m])
            b.setObjectName("segBtn")
            b.setCheckable(True)
            b.setAccessibleName(f"{MODE_LABELS[m]} view")
            b.setShortcut(f"Alt+{i + 1}")
            b.clicked.connect(lambda _=False, mode=m: self.presenter.on_mode_changed(mode))
            self.mode_buttons[m] = b
            bar.addWidget(b)
        self.encoding = style_combo(QComboBox())
        self.encoding.setObjectName("encodingCombo")
        self.encoding.setAccessibleName("Text encoding")
        self.encoding.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.encoding.setMinimumContentsLength(5)
        self.encoding.addItems(ENCODINGS)
        self.encoding.activated.connect(lambda _i: self.presenter.on_encoding_changed(self.encoding.currentText()))
        self.invis = QPushButton("¶ Invisibles")
        self.invis.setObjectName("segBtn")
        self.invis.setCheckable(True)
        self.invis.setAccessibleName("Show invisible characters")
        self.invis.setShortcut("Ctrl+Shift+I")
        self.invis.toggled.connect(lambda on: self.presenter.on_invisible_toggled(on))
        self.minify = QPushButton("Minify")
        self.minify.setObjectName("segBtn")
        self.minify.setCheckable(True)
        self.minify.setAccessibleName("Minify JSON")
        self.minify.setShortcut("Ctrl+Shift+M")
        self.minify.toggled.connect(lambda on: self.presenter.on_minify_toggled(on))
        self.reload_btn = QPushButton("Reload")
        self.reload_btn.setObjectName("segBtn")
        self.reload_btn.setAccessibleName("Reload value")
        self.reload_btn.setToolTip("Read this value from the server again (Shift+F5)")
        self.reload_btn.setShortcut("Shift+F5")
        self.reload_btn.setEnabled(False)
        self.reload_btn.clicked.connect(lambda: self.presenter.on_reload())
        self.edit_btn = QPushButton("Edit")
        self.edit_btn.setObjectName("segBtn")
        self.edit_btn.setAccessibleName("Edit value")
        self.edit_btn.setVisible(False)
        self._edit_wanted = False
        self._chrome_on = False
        self.edit_btn.clicked.connect(lambda: self.presenter.on_edit())
        self.add_btn = QPushButton("Add field")
        self.add_btn.setObjectName("segBtn")
        self.add_btn.setAccessibleName("Add field")
        self.add_btn.clicked.connect(lambda: self.presenter.on_add_field())
        self.del_btn = QPushButton("Delete")
        self.del_btn.setObjectName("segBtn")
        self.del_btn.setAccessibleName("Delete field")
        self.del_btn.clicked.connect(lambda: self.presenter.on_delete_field())
        for b in (self.add_btn, self.del_btn):
            b.setVisible(False)
        self._coll_wanted = False
        self.copy_btn = QPushButton()
        self.copy_btn.setObjectName("copyBtn")
        self.copy_btn.setText("Copy ▾")
        self.copy_btn.setAccessibleName("Copy value")
        menu = QMenu(self.copy_btn)
        for label, fmt in (("Copy value (as text)", "raw"), ("Copy as hex", "hex"),
                           ("Copy as escaped string", "escaped"), ("Copy key name", "key")):
            act = QAction(label, self)
            act.triggered.connect(lambda _=False, f=fmt: self.presenter.on_copy(f))
            menu.addAction(act)
        self.copy_btn.setMenu(menu)
        self.toolbar = QWidget(objectName="valueToolbar")
        tl = QVBoxLayout(self.toolbar)          # two rows so nothing is squeezed at the minimum pane width
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(theme.GAP_S)
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(theme.GAP_S)
        seg = QWidget()
        seg.setLayout(bar)
        self.seg = seg
        row1.addWidget(seg)
        row1.addWidget(self.encoding)
        row1.addStretch(1)
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(theme.GAP_S)
        row2.addStretch(1)
        row2.addWidget(self.minify)
        row2.addWidget(self.invis)
        row2.addWidget(self.copy_btn)
        tl.addLayout(row1)
        tl.addLayout(row2)

        self.banner = QLabel(wordWrap=True, objectName="valueBanner")
        self.banner.hide()

        # body
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setObjectName("valueEdit")
        self.text.setFont(_mono())
        self.text.setAccessibleName("Value")
        self._highlighter = JsonHighlighter(self.text.document())
        self._highlighter.setDocument(None)
        self.table = QTableWidget()
        self.table.setObjectName("pagedTable")
        self.table.setAccessibleName("Value items")
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._row_changed)
        style_table(self.table)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setFont(_mono())
        self.msg_title = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="valueMsgTitle")
        self.msg_text = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True, objectName="muted")
        self.msg_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.retry_btn = QPushButton("Retry")
        self.retry_btn.clicked.connect(lambda: self.presenter.on_retry())
        mbox = QVBoxLayout()
        mbox.addStretch(1)
        mbox.addWidget(self.msg_title)
        mbox.addWidget(self.msg_text)
        mbox.addWidget(self.retry_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        mbox.addStretch(1)
        self.msg = QWidget()
        self.msg.setLayout(mbox)
        self.stack = QStackedWidget()
        self.stream_view = StreamView()
        for w in (self.msg, self.text, self.table, self.stream_view):
            self.stack.addWidget(w)
        self.stack_card = card(self.stack)

        # footer
        self.left = QLabel(objectName="muted")
        self.badges = QLabel(objectName="valueBadges")
        self.more = QPushButton()
        self.more.setObjectName("pageBtn")
        self.more.setAccessibleName("Next page")
        self.more.setShortcut("Alt+Right")
        self.more.clicked.connect(lambda: self.presenter.on_load_more())
        self.prev = QPushButton("Previous")
        self.prev.setObjectName("pageBtn")
        self.prev.setAccessibleName("Previous page")
        self.prev.setShortcut("Alt+Left")
        self.prev.clicked.connect(lambda: self.presenter.on_prev_page())
        self.prev.hide()
        self.filter = QLineEdit()
        self.filter.setObjectName("filterEdit")
        self.filter.setPlaceholderText("Filter loaded rows")
        self.filter.setAccessibleName("Filter rows")
        self.filter.setAccessibleDescription("Case-insensitive match over the rows loaded so far")
        self.filter.setClearButtonEnabled(True)
        self.filter.hide()
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(150)
        self._filter_timer.timeout.connect(lambda: self.presenter.on_filter_changed(self.filter.text()))
        self.filter.textChanged.connect(lambda _t: self._filter_timer.start())
        info = QHBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(theme.GAP_S)
        info.addWidget(self.left)
        info.addWidget(self.badges, 1)
        pager = QHBoxLayout()
        pager.setContentsMargins(0, 0, 0, 0)
        pager.setSpacing(theme.GAP_S)
        pager.addWidget(self.filter, 1)
        pager.addWidget(self.prev)
        pager.addWidget(self.more)
        self.pager_row = QWidget()
        self.pager_row.setLayout(pager)
        foot = QVBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(theme.GAP_S)
        foot.addLayout(info)
        foot.addWidget(self.pager_row)
        self.footer = QWidget()
        self.footer.setLayout(foot)

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(theme.GAP_S)
        col.addLayout(head)
        metarow = QHBoxLayout()                     # info on its own line so the action buttons never squeeze it
        metarow.addWidget(self.meta_label, 1)
        metarow.addWidget(self.fresh)
        metarow.setContentsMargins(0, 0, 0, 0)
        metarow.setSpacing(theme.GAP_S)
        col.addLayout(metarow)
        actions = QHBoxLayout()
        actions.addStretch(1)
        for b in (self.add_btn, self.del_btn, self.edit_btn, self.reload_btn):
            actions.addWidget(b)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(theme.GAP_S)
        col.addLayout(actions)
        col.addWidget(self.toolbar)
        col.addWidget(self.banner)
        col.addWidget(self.stack_card, 1)
        col.addWidget(self.footer)
        plain_labels(self)
        self.show_hint()

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    # ---- view API used by the presenter -----------------------------------------
    def _chrome(self, visible: bool) -> None:
        self._chrome_on = visible
        self.edit_btn.setVisible(visible and self._edit_wanted)
        for b in (self.add_btn, self.del_btn):
            b.setVisible(visible and self._coll_wanted)
        for w in (self.toolbar, self.footer, self.meta_label, self.fresh, self.reload_btn, self.name_label, self.type_label):
            w.setVisible(visible)
        self.banner.setVisible(visible and bool(self.banner.text()))

    def show_stream(self) -> None:
        """The stream viewer has its own tabs and footer; the header, Reload and freshness stay."""
        for w in (self.toolbar, self.footer, self.banner):
            w.setVisible(False)
        self.stack.setCurrentWidget(self.stream_view)

    def set_edit_state(self, visible: bool, enabled: bool, tip: str) -> None:
        self._edit_wanted = visible
        self.edit_btn.setVisible(visible and self._chrome_on)
        self.edit_btn.setEnabled(enabled)
        self.edit_btn.setToolTip("Edit this value (asks for confirmation before it is saved)" if enabled else tip)

    def set_collection_actions(self, visible: bool, can_add: bool, can_delete: bool, tip: str,
                               noun: str = "field") -> None:
        self._coll_wanted = visible
        for b in (self.add_btn, self.del_btn):
            b.setVisible(visible and self._chrome_on)
        self.add_btn.setText(f"Add {noun}")
        self.add_btn.setAccessibleName(f"Add {noun}")
        self.del_btn.setAccessibleName(f"Delete {noun}")
        self.add_btn.setEnabled(can_add)
        self.del_btn.setEnabled(can_delete)
        self.add_btn.setToolTip(f"Add a {noun} to this value" if can_add else tip)
        self.del_btn.setToolTip(f"Delete the selected {noun} (asks for confirmation)" if can_delete
                                else f"Select a {noun} to delete it" if can_add else tip)

    def set_reload_enabled(self, enabled: bool) -> None:
        self.reload_btn.setEnabled(enabled)
        self.reload_btn.setToolTip("Read this value from the server again (Shift+F5)" if enabled
                                   else "Reload is not available right now")

    def set_freshness(self, text: str, stale: bool, tip: str) -> None:
        self.fresh.setText(text)
        self.fresh.setToolTip(tip)
        self.fresh.setProperty("stale", stale)
        self.fresh.style().unpolish(self.fresh)
        self.fresh.style().polish(self.fresh)
        self.fresh.setAccessibleName(f"Value freshness: {text}" if text else "Value freshness")
        self.fresh.setAccessibleDescription("Value is old" if stale else "")

    def show_hint(self) -> None:
        self._chrome(False)
        self.msg_title.setText("No key selected")
        self.msg_text.setText("Pick a key in the tree to read its value.")
        self.retry_btn.hide()
        self.stack.setCurrentWidget(self.msg)

    def show_loading(self, title: str) -> None:
        self._chrome(False)
        self.msg_title.setText("Reading value…")
        self.msg_text.setText(title)
        self.retry_btn.hide()
        self.stack.setCurrentWidget(self.msg)

    def show_message(self, title: str, text: str, retry: bool) -> None:
        self._chrome(False)
        self.msg_title.setText(title)
        self.msg_text.setText(text)
        self.retry_btn.setVisible(retry)
        self.stack.setCurrentWidget(self.msg)

    def show_header(self, name: str, typ: str, meta: str) -> None:
        self._chrome(True)
        self.name_label.setText(name)
        self.name_label.setToolTip(plain_tip(name))
        self.type_label.setText(typ)
        self.type_label.setProperty("typ", typ)
        self.type_label.style().unpolish(self.type_label)
        self.type_label.style().polish(self.type_label)
        self.meta_label.setText(meta)

    def set_controls(self, modes: list[str], mode: str, encoding: str, invisible: bool, copyable: bool) -> None:
        self.seg.setVisible("raw" in modes)
        self.encoding.setVisible("raw" in modes)
        for m, b in self.mode_buttons.items():
            b.setChecked(m == mode)
        self.encoding.setEnabled(mode == "text")
        self.encoding.setCurrentText(encoding)
        self.invis.setEnabled(mode != "hex")
        self.invis.blockSignals(True)
        self.invis.setChecked(invisible)
        self.invis.blockSignals(False)
        self.copy_btn.setEnabled(copyable)

    def set_value_font(self, family: str, size: int) -> None:
        value_font(self.text, family, size)
        for table in [self.table, *self.stream_view.findChildren(QTableWidget)]:
            value_font(table, family, size)
            table.verticalHeader().setDefaultSectionSize(max(theme.ROW, size + 14))
        for box in self.stream_view.findChildren(QPlainTextEdit):
            value_font(box, family, size)

    def show_text(self, text: str, flags: list[str]) -> None:
        pretty = "json" in flags
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap if self.mode_buttons["hex"].isChecked() or pretty
                                  else QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._highlighter.setDocument(self.text.document() if pretty else None)
        self.text.setPlainText(text)          # plain text only: stored values are untrusted
        self.stack.setCurrentWidget(self.text)

    def _row_changed(self) -> None:
        if self.presenter is not None:
            rows = sorted({i.row() for i in self.table.selectedIndexes()})
            self.presenter.on_row_selected(rows[0] if rows else None)

    def show_table(self, columns: list[str], rows: list[list[str]], append: bool) -> None:
        t = self.table
        t.blockSignals(True)
        t.setUpdatesEnabled(False)
        if not append:
            t.clear()
            t.setColumnCount(len(columns))
            t.setHorizontalHeaderLabels(columns)
            t.setRowCount(0)
        start = t.rowCount()
        t.setRowCount(start + len(rows))
        for r, row in enumerate(rows):
            for c, cell in enumerate(row):
                item = QTableWidgetItem(cell)
                item.setToolTip(plain_tip(cell[:2000]))
                if columns[c] in ("score", "index"):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                t.setItem(start + r, c, item)
        if not append:
            t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
            t.resizeColumnToContents(0)
        t.setUpdatesEnabled(True)
        t.blockSignals(False)
        self.stack.setCurrentWidget(t)

    def set_footer(self, left: str, badges: list[str], more_label: str) -> None:
        self.left.setText(left)
        self.badges.setText("   ".join(f"[{b}]" for b in badges))
        self.more.setText(more_label)
        self.more.setVisible(bool(more_label))
        self._sync_pager_row()

    def set_json_options(self, visible: bool, minify: bool) -> None:
        self.minify.setVisible(visible)
        self.minify.blockSignals(True)
        self.minify.setChecked(minify)
        self.minify.blockSignals(False)

    def set_pager(self, can_prev: bool) -> None:
        self.prev.setVisible(can_prev)
        self._sync_pager_row()

    def _sync_pager_row(self) -> None:
        self.pager_row.setVisible(not (self.filter.isHidden() and self.prev.isHidden() and self.more.isHidden()))

    def set_filter_visible(self, visible: bool) -> None:
        self.filter.setVisible(visible)
        self._sync_pager_row()

    def set_filter_text(self, text: str) -> None:
        self._filter_timer.stop()
        self.filter.blockSignals(True)
        self.filter.setText(text)
        self.filter.blockSignals(False)

    def set_banner(self, text: str) -> None:
        self.banner.setText(text)
        self.banner.setVisible(bool(text))

    def set_clipboard(self, text: str) -> None:
        QApplication.clipboard().setText(text)
