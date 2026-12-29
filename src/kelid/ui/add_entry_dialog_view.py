"""Qt view for adding a stream entry. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QPlainTextEdit, QPushButton, QSplitter,
                               QVBoxLayout, QWidget)

from kelid.ui import theme
from kelid.ui.layout import style_combo


class AddEntryDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setModal(True)
        self.setWindowTitle("Add stream entry")
        self.setMinimumSize(*theme.MIN_EDIT_DIALOG)
        self.env = QLabel(objectName="envPill")
        self.key_label = QLabel(objectName="valueName")
        self.key_label.setTextFormat(Qt.TextFormat.PlainText)
        self.id_edit = QLineEdit(placeholderText="ID: automatic")
        self.id_edit.setAccessibleName("Entry ID (empty for automatic)")
        self.trim = style_combo(QComboBox())
        self.trim.addItems(["No trimming", "Trim: MAXLEN", "Trim: MINID"])
        self.trim.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.trim.setMinimumContentsLength(18)
        self.trim.setAccessibleName("Trimming")
        self.threshold = QLineEdit(objectName="shortEdit", placeholderText="Limit")
        self.threshold.setAccessibleName("Trim threshold")
        self.approx = QCheckBox("Approximate (~)")
        self.fields = QListWidget()
        self.fields.setAccessibleName("Fields")
        self.add_field = QPushButton("+ Field")
        self.add_field.setToolTip("Add a field (Ctrl+Shift+N)")
        self.remove_field = QPushButton("Remove")
        self.remove_field.setToolTip("Remove the selected field (Ctrl+Delete)")
        self.name = QLineEdit(placeholderText="Field name (\\xNN for special bytes)")
        self.name.setAccessibleName("Field name")
        self.text_btn = QPushButton("Text", objectName="segBtn")
        self.raw_btn = QPushButton("Raw bytes", objectName="segBtn")
        self.modes = QButtonGroup(self)
        for b in (self.text_btn, self.raw_btn):
            b.setCheckable(True)
            self.modes.addButton(b)
        self.value = QPlainTextEdit()
        self.value.setAccessibleName("Field value")
        self.value.setTabChangesFocus(True)
        self.info = QLabel(objectName="muted")
        self.error = QLabel(objectName="error", wordWrap=True)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.check = QPushButton("Check now")
        self.cancel = QPushButton("Cancel")
        self.add = QPushButton("Add entry", objectName="primary")
        for b in (self.add_field, self.remove_field, self.text_btn, self.raw_btn, self.check, self.cancel, self.add):
            b.setAutoDefault(False)                    # plain Enter never writes

        def row(*items) -> QHBoxLayout:
            lay = QHBoxLayout()
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(theme.GAP_S)
            for w, stretch in items:
                if w is None:
                    lay.addStretch(stretch)
                else:
                    lay.addWidget(w, stretch)
            return lay
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(theme.GAP_S)
        ll.addWidget(self.fields, 1)
        ll.addLayout(row((self.add_field, 0), (self.remove_field, 0), (None, 1)))
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(theme.GAP_S)
        rl.addLayout(row((self.name, 1), (self.text_btn, 0), (self.raw_btn, 0)))
        rl.addWidget(self.value, 1)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(theme.HANDLE_W)
        split.setStretchFactor(1, 1)
        split.setSizes([180, 420])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL)
        lay.setSpacing(theme.GAP_M)
        lay.addLayout(row((self.env, 0), (self.key_label, 1)))
        lay.addLayout(row((self.id_edit, 1), (self.trim, 0), (self.threshold, 0), (self.approx, 0)))
        lay.addWidget(split, 1)
        lay.addWidget(self.error)
        lay.addLayout(row((self.info, 1), (self.check, 0), (self.cancel, 0), (self.add, 0)))

        self.fields.currentRowChanged.connect(lambda i: self.presenter.on_field_selected(i))
        self.add_field.clicked.connect(lambda: self.presenter.on_add_field())
        self.remove_field.clicked.connect(lambda: self.presenter.on_remove_field())
        self.name.textChanged.connect(lambda _t: self.presenter.on_field_edited())
        self.value.textChanged.connect(lambda: self.presenter.on_field_edited())
        self.text_btn.clicked.connect(lambda: self.presenter.on_mode_changed("text"))
        self.raw_btn.clicked.connect(lambda: self.presenter.on_mode_changed("raw"))
        for signal in (self.id_edit.textChanged, self.threshold.textChanged, self.trim.currentIndexChanged,
                       self.approx.toggled):
            signal.connect(lambda *_: self.presenter.on_changed())
        self.check.clicked.connect(lambda: self.presenter.on_check())
        self.cancel.clicked.connect(lambda: self.presenter.on_cancel())
        self.add.clicked.connect(lambda: self.presenter.on_add())
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.add.click)
        QShortcut(QKeySequence("Ctrl+Shift+N"), self, activated=self.add_field.click)
        QShortcut(QKeySequence("Ctrl+Delete"), self, activated=self.remove_field.click)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    def reject(self) -> None:                      # Esc and the close button
        self.presenter.on_cancel() if self.presenter else super().reject()

    def set_title(self, label: str, env: str, color: str) -> None:
        self.key_label.setText(label)
        self.env.setText(env.upper())
        self.env.setStyleSheet(f"background: {color};")

    def set_fields(self, labels: list[str], current: int) -> None:
        self.fields.blockSignals(True)
        self.fields.clear()
        self.fields.addItems(labels)
        self.fields.setCurrentRow(current)
        self.fields.blockSignals(False)

    def set_field(self, name: str, value: str, mode: str) -> None:
        for w in (self.name, self.value):
            w.blockSignals(True)
        self.name.setText(name)
        self.value.setPlainText(value)
        for w in (self.name, self.value):
            w.blockSignals(False)
        (self.raw_btn if mode == "raw" else self.text_btn).setChecked(True)

    def get_field_name(self) -> str:
        return self.name.text()

    def get_field_value(self) -> str:
        return self.value.toPlainText()

    def get_id_text(self) -> str:
        return self.id_edit.text()

    def get_trim(self) -> tuple[int, str, bool]:
        return self.trim.currentIndex(), self.threshold.text(), self.approx.isChecked()

    def set_trim_enabled(self, on: bool) -> None:
        self.threshold.setEnabled(on)
        self.approx.setEnabled(on)

    def set_remove_enabled(self, on: bool) -> None:
        self.remove_field.setEnabled(on)

    def set_info(self, text: str) -> None:
        self.info.setText(text)

    def show_error(self, text: str) -> None:
        self.error.setText(text)

    def set_add_enabled(self, on: bool) -> None:
        self.add.setEnabled(on)

    def set_busy(self, busy: bool) -> None:
        if busy:
            self.add.setEnabled(False)

    def set_check_visible(self, on: bool) -> None:
        self.check.setVisible(on)

    def close_dialog(self, accepted: bool) -> None:
        self.done(QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected)
