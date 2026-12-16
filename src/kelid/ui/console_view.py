"""Qt view for a server's console window. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut, QTextCharFormat, QColor
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)

from kelid.ui import theme

COLORS = {"cmd": "#E8EAF0", "reply": "#B4F0C8", "error": "#FF8A80", "info": "#9AA1B2", "warn": "#F5B544"}


class _Input(QLineEdit):
    """Up and Down walk the history instead of moving the cursor."""
    def __init__(self, owner):
        super().__init__()
        self._owner = owner

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self._owner.presenter is not None:
            self._owner.presenter.on_history_step(e.key() == Qt.Key.Key_Up, self.text())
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

        self.input.returnPressed.connect(lambda: self.presenter.on_submit(self.input.text()))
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
        head.addWidget(self.raw)
        head.addWidget(self.hist_btn)
        row = QHBoxLayout()
        row.setSpacing(theme.GAP_S)
        row.addWidget(self.prompt)
        row.addWidget(self.input, 1)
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
        self.input.setText(text)

    def set_busy(self, busy: bool) -> None:
        self.input.setEnabled(not busy)
        self.status.setText("Running…" if busy else self.status.text())
        if not busy:
            self.input.setFocus()

    def set_status(self, text: str) -> None:
        self.status.setText(text)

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
