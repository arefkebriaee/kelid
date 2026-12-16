"""Qt view for the bulk-delete dialog. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget

from kelid.ui import theme


class BulkDeleteDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setModal(True)
        self.setMinimumSize(*theme.MIN_BULK_DIALOG)
        self.filter = QLabel(wordWrap=True)
        self.headline = QLabel(wordWrap=True)
        self.headline.setObjectName("valueMsgTitle")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.detail = QPlainTextEdit(readOnly=True)
        self.detail.setAccessibleName("Matching keys and report")
        self.typed_label = QLabel()
        self.typed = QLineEdit()
        self.typed.setAccessibleName("Confirmation text")
        self.ok = QPushButton("Delete", objectName="primary")
        self.cancel = QPushButton("Cancel")
        self.ok.clicked.connect(lambda: self.presenter.on_primary(self.typed.text()))
        self.cancel.clicked.connect(lambda: self.presenter.on_cancel())
        self.typed.textChanged.connect(lambda t: self.presenter and self.presenter.on_typed(t))
        self.typed.returnPressed.connect(lambda: self.ok.isEnabled() and self.ok.click())
        row = QHBoxLayout()
        row.setSpacing(theme.GAP_S)
        row.addStretch(1)
        row.addWidget(self.cancel)
        row.addWidget(self.ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL)
        lay.setSpacing(theme.GAP_M)
        for w in (self.filter, self.headline, self.bar):
            lay.addWidget(w)
        lay.addWidget(self.detail, 1)
        lay.addWidget(self.typed_label)
        lay.addWidget(self.typed)
        lay.addLayout(row)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def reject(self) -> None:                      # Esc and the window's close button go through the presenter
        if self.presenter is not None:
            self.presenter.on_cancel()
        else:
            super().reject()

    # ---- view API used by the presenter
    def set_content(self, title: str, filter_text: str) -> None:
        self.setWindowTitle(title)
        self.filter.setText(filter_text)

    def set_headline(self, text: str) -> None:
        self.headline.setText(text)

    def set_detail(self, text: str) -> None:
        self.detail.setPlainText(text)

    def set_progress(self, value: int | None, maximum: int) -> None:
        if value is None:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, max(1, maximum))
            self.bar.setValue(value)

    def set_typed_prompt(self, prompt: str) -> None:
        self.typed_label.setText(prompt)
        self.typed_label.setVisible(bool(prompt))
        self.typed.setVisible(bool(prompt))
        if prompt:
            self.typed.clear()
            self.typed.setFocus()

    def set_buttons(self, primary: str, primary_enabled: bool, primary_visible: bool, cancel: str, cancel_enabled: bool) -> None:
        self.ok.setText(primary)
        self.ok.setEnabled(primary_enabled)
        self.ok.setVisible(primary_visible)
        self.ok.setProperty("destructive", primary != "Close")
        self.ok.style().unpolish(self.ok)
        self.ok.style().polish(self.ok)
        self.cancel.setText(cancel)
        self.cancel.setEnabled(cancel_enabled)
        self.cancel.setVisible(cancel_enabled or cancel == "Stopping…")

    def close_dialog(self) -> None:
        super().reject()
