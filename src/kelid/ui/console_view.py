"""Qt view for a server's console window. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut, QTextCharFormat, QColor
from PySide6.QtWidgets import (QApplication, QCheckBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from kelid.ui import theme

COLORS = {"cmd": "#E8EAF0", "reply": "#B4F0C8", "error": "#FF8A80", "info": "#9AA1B2", "warn": "#F5B544"}


class _Input(QPlainTextEdit):
    """Enter sends, Shift+Enter adds a line; Up and Down walk the history while the cursor is on the first or last line."""
    def __init__(self, owner):
        super().__init__()
        self._owner = owner
        self.setTabChangesFocus(True)

    def keyPressEvent(self, e) -> None:
        key, mods = e.key(), e.modifiers()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (mods & Qt.KeyboardModifier.ShiftModifier):
            self._owner.submit()
            return
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self._owner.presenter is not None:
            block, last = self.textCursor().blockNumber(), self.document().blockCount() - 1
            if (key == Qt.Key.Key_Up and block == 0) or (key == Qt.Key.Key_Down and block == last):
                self._owner.presenter.on_history_step(key == Qt.Key.Key_Up, self.toPlainText())
                return
        super().keyPressEvent(e)


class ConsoleView(QWidget):
    def __init__(self):
        super().__init__()
        self.presenter = None
        self.setMinimumSize(*theme.MIN_CONSOLE_WINDOW)
        self.resize(960, 560)
        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        mono.setPointSizeF(10)
        self.title = QLabel()
        self.pill = QLabel(objectName="envPill")
        self.status = QLabel(objectName="muted")
        self.out = QPlainTextEdit(readOnly=True)
        self.out.setFont(mono)
        self.out.setAccessibleName("Console output")
        self.out.setMaximumBlockCount(20_000)
        self.prompt = QLabel()
        self.prompt.setFont(mono)
        self.input = _Input(self)
        self.input.setFont(mono)
        self.input.setAccessibleName("Command")
        self.input.setPlaceholderText("Command (Shift+Enter: new line)")
        self.input.setFixedHeight(self.input.fontMetrics().lineSpacing() * 3 + 14)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setToolTip("Stop the waiting command: the connection is closed, so the server drops the wait")
        self.cancel_btn.setVisible(False)
        self.expand_btn = QPushButton("Show all")
        self.expand_btn.setToolTip("Show the whole reply that was cut")
        self.expand_btn.setVisible(False)
        self.copy_btn = QPushButton("Copy as redis-cli")
        self.copy_btn.setToolTip("Copy the last command as a redis-cli shell line (the password is never included)")
        self.copy_btn.setEnabled(False)
        self.run_btn = QPushButton("Run")
        self.run_btn.setToolTip("Send the input, or only the selected lines")
        self.raw = QCheckBox("Raw output")
        self.raw.setToolTip("Like redis-cli --raw: plain values, one per line")
        self.hist_btn = QPushButton("History")
        self.hist_btn.setCheckable(True)
        self.hist_btn.setToolTip("Search the command history (Ctrl+R)")
        self.hist_search = QLineEdit()
        self.hist_search.setPlaceholderText("Search history")
        self.hist_search.setAccessibleName("Search history")
        self.hist_list = QListWidget()
        self.hist_list.setAccessibleName("History matches")
        self.hist_panel = QWidget()
        hp = QVBoxLayout(self.hist_panel)
        hp.setContentsMargins(0, 0, 0, 0)
        hp.addWidget(self.hist_search)
        hp.addWidget(self.hist_list, 1)
        self.hist_panel.setVisible(False)
        self.hist_panel.setFixedWidth(260)

        self.run_btn.clicked.connect(self.submit)
        self.cancel_btn.clicked.connect(lambda: self.presenter.on_cancel())
        self.expand_btn.clicked.connect(lambda: self.presenter.on_show_all())
        self.copy_btn.clicked.connect(lambda: self.presenter.on_copy_cli())
        self.raw.toggled.connect(lambda on: self.presenter.on_raw_changed(on))
        self.hist_btn.toggled.connect(lambda on: self.presenter.on_history_toggle(on))
        self.hist_search.textChanged.connect(lambda t: self.presenter.on_history_search(t))
        self.hist_list.itemActivated.connect(lambda it: self.presenter.on_history_pick(it.text()))
        QShortcut(QKeySequence("Ctrl+R"), self, activated=lambda: self.hist_btn.setChecked(not self.hist_btn.isChecked()))

        head = QHBoxLayout()
        head.setSpacing(theme.GAP_S)
        head.addWidget(self.pill)
        head.addWidget(self.title, 1)
        head.addWidget(self.status)
        head.addWidget(self.cancel_btn)
        head.addWidget(self.expand_btn)
        head.addWidget(self.copy_btn)
        head.addWidget(self.raw)
        head.addWidget(self.hist_btn)
        row = QHBoxLayout()
        row.setSpacing(theme.GAP_S)
        row.addWidget(self.prompt, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.input, 1)
        row.addWidget(self.run_btn, 0, Qt.AlignmentFlag.AlignTop)
        left = QVBoxLayout()
        left.setSpacing(theme.GAP_M)
        left.addLayout(head)
        left.addWidget(self.out, 1)
        left.addLayout(row)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL)
        lay.setSpacing(theme.GAP_M)
        lay.addLayout(left, 1)
        lay.addWidget(self.hist_panel)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def submit(self) -> None:
        """The selected lines if there is a selection, else everything typed."""
        if self.presenter is None:
            return
        sel = self.input.textCursor().selectedText().replace("\u2029", "\n")
        self.presenter.on_submit(sel if sel.strip() else self.input.toPlainText())

    def closeEvent(self, e) -> None:
        if self.presenter is not None:
            self.presenter.on_closed()
        super().closeEvent(e)

    # ---- view API used by the presenter
    def set_identity(self, title: str, env: str, color: str) -> None:
        self.setWindowTitle(title)
        self.title.setText(title)
        self.pill.setText(env.upper())
        self.pill.setStyleSheet(f"background: {color};")

    def set_prompt(self, text: str) -> None:
        self.prompt.setText(text)

    def append(self, text: str, kind: str) -> None:
        cur = self.out.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(COLORS.get(kind, "#E8EAF0")))
        if self.out.document().characterCount() > 1:
            cur.insertBlock()
        cur.insertText(text, fmt)
        self.out.verticalScrollBar().setValue(self.out.verticalScrollBar().maximum())

    def clear_output(self) -> None:
        self.out.clear()

    def set_input(self, text: str) -> None:
        self.input.setPlainText(text)
        self.input.moveCursor(self.input.textCursor().MoveOperation.End)

    def set_busy(self, busy: bool) -> None:
        self.input.setEnabled(not busy)
        self.run_btn.setEnabled(not busy)
        self.status.setText("Running…" if busy else self.status.text())
        if not busy:
            self.input.setFocus()

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def set_cancellable(self, on: bool) -> None:
        self.cancel_btn.setVisible(on)

    def set_expandable(self, on: bool) -> None:
        self.expand_btn.setVisible(on)

    def set_copyable(self, on: bool) -> None:
        self.copy_btn.setEnabled(on)

    def copy_text(self, text: str) -> None:
        QApplication.clipboard().setText(text)

    def show_history(self, items: list[str]) -> None:
        self.hist_list.clear()
        self.hist_list.addItems(items[:200])

    def set_history_visible(self, visible: bool) -> None:
        self.hist_panel.setVisible(visible)
        if self.hist_btn.isChecked() != visible:
            self.hist_btn.setChecked(visible)
        if visible:
            self.hist_search.setFocus()
        else:
            self.input.setFocus()

    def close_window(self) -> None:
        self.close()
