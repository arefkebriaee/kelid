"""Qt view for creating a string key and editing a string value. Only gets/sets widgets and forwards events."""
from __future__ import annotations

from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)

from kelid.ui import theme
from kelid.ui.layout import style_combo, value_font


class EditDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setModal(True)
        self.setMinimumSize(*theme.MIN_EDIT_DIALOG)
        self.key_label = QLabel(objectName="valueName")
        self.key_edit = QLineEdit(placeholderText="Key name (\\xNN for special bytes)")
        self.key_edit.setAccessibleName("Key name")
        self.field_edit = QLineEdit(placeholderText="Field name (\\xNN for special bytes)")
        self.field_edit.setAccessibleName("Field name")
        self.field_edit.setVisible(False)
        self.type_combo = style_combo(QComboBox())
        self.type_combo.setAccessibleName("Key type")
        self.type_combo.setVisible(False)
        self.type_combo.currentTextChanged.connect(lambda t: self.presenter and t and self.presenter.on_type_changed(t))
        self.text_btn = QPushButton("Text", objectName="segBtn")
        self.raw_btn = QPushButton("Raw bytes", objectName="segBtn")
        for b in (self.text_btn, self.raw_btn):
            b.setCheckable(True)
        self.modes = QButtonGroup(self)
        self.modes.setExclusive(True)
        self.modes.addButton(self.text_btn)
        self.modes.addButton(self.raw_btn)
        self.text_btn.clicked.connect(lambda: self.presenter.on_mode_changed("text"))
        self.raw_btn.clicked.connect(lambda: self.presenter.on_mode_changed("raw"))
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName("Value")
        self.editor.setTabChangesFocus(True)
        self.editor.textChanged.connect(lambda: self.presenter and self.presenter.on_text_changed())
        self.key_edit.textChanged.connect(lambda _t: self.presenter and self.presenter.on_text_changed())
        self.field_edit.textChanged.connect(lambda _t: self.presenter and self.presenter.on_text_changed())
        self.ttl = QLineEdit(objectName="shortEdit", placeholderText="TTL s")
        self.ttl.setAccessibleName("TTL in seconds (optional)")
        self.ttl.textChanged.connect(lambda _t: self.presenter and self.presenter.on_text_changed())
        self.format_btn = QPushButton("Format", objectName="segBtn")
        self.format_btn.setToolTip("Re-indent this JSON. Only spaces and line breaks change.")
        self.format_btn.clicked.connect(lambda: self.presenter.on_format())
        self.info = QLabel(objectName="muted")
        self.error = QLabel(objectName="error", wordWrap=True)
        self.check = QPushButton("Check now")
        self.save = QPushButton("Save", objectName="primary")
        self.cancel = QPushButton("Cancel")
        self.save.clicked.connect(lambda: self.presenter.on_save())
        self.cancel.clicked.connect(lambda: self.presenter.on_cancel())
        self.check.clicked.connect(lambda: self.presenter.on_check())
        self.check.setVisible(False)
        head = QHBoxLayout()
        head.setSpacing(theme.GAP_S)
        head.addWidget(self.type_combo)
        head.addWidget(self.key_label, 1)
        head.addWidget(self.key_edit, 1)
        head.addWidget(self.ttl)
        modes = QHBoxLayout()
        modes.setSpacing(theme.GAP_S)
        modes.addWidget(self.field_edit, 10)
        modes.addStretch(1)
        modes.addWidget(self.format_btn)
        modes.addWidget(self.text_btn)
        modes.addWidget(self.raw_btn)
        foot = QHBoxLayout()
        foot.setSpacing(theme.GAP_S)
        foot.addWidget(self.info, 1)
        foot.addWidget(self.check)
        foot.addWidget(self.cancel)
        foot.addWidget(self.save)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL, theme.MARGIN_PANEL)
        lay.setSpacing(theme.GAP_M)
        lay.addLayout(head)
        lay.addLayout(modes)
        lay.addWidget(self.editor, 1)
        lay.addWidget(self.error)
        lay.addLayout(foot)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    # ---- view API used by the presenter
    def set_mode_options(self, text_enabled: bool, reason: str) -> None:
        self.text_btn.setEnabled(text_enabled)
        self.text_btn.setToolTip("" if text_enabled else reason)

    def set_mode(self, mode: str) -> None:
        (self.text_btn if mode == "text" else self.raw_btn).setChecked(True)

    def set_title(self, title: str, label: str, editable_key: bool) -> None:
        self.setWindowTitle(title)
        self.key_label.setText(label)
        self.key_label.setVisible(not editable_key)
        self.key_edit.setVisible(editable_key)

    def set_text(self, text: str) -> None:
        self.editor.blockSignals(True)
        self.editor.setPlainText(text)
        self.editor.blockSignals(False)

    def replace_text(self, text: str) -> None:
        """Like set_text, but the user can undo it."""
        cursor = self.editor.textCursor()
        cursor.select(cursor.SelectionType.Document)
        cursor.insertText(text)

    def set_format_visible(self, visible: bool) -> None:
        self.format_btn.setVisible(visible)

    def set_value_font(self, family: str, size: int) -> None:
        value_font(self.editor, family, size)

    def get_text(self) -> str:
        return self.editor.toPlainText()

    def set_field_visible(self, visible: bool) -> None:
        self.field_edit.setVisible(visible)

    def get_field_text(self) -> str:
        return self.field_edit.text()

    def set_type_options(self, types: list[str]) -> None:
        self.type_combo.blockSignals(True)
        self.type_combo.clear()
        self.type_combo.addItems(types)
        self.type_combo.blockSignals(False)
        self.type_combo.setVisible(bool(types))

    def get_type(self) -> str:
        return self.type_combo.currentText()

    def get_key_text(self) -> str:
        return self.key_edit.text()

    def get_ttl_text(self) -> str:
        return self.ttl.text()

    def set_ttl_visible(self, visible: bool) -> None:
        self.ttl.setVisible(visible)

    def set_info(self, text: str) -> None:
        self.info.setText(text)

    def show_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.setVisible(bool(text))

    def set_save_enabled(self, enabled: bool) -> None:
        self.save.setEnabled(enabled)

    def set_busy(self, busy: bool) -> None:
        for w in (self.editor, self.key_edit, self.field_edit, self.type_combo, self.ttl, self.text_btn, self.raw_btn, self.save, self.check, self.format_btn):
            w.setEnabled(not busy)

    def set_check_visible(self, visible: bool) -> None:
        self.check.setVisible(visible)

    def close_dialog(self, accepted: bool) -> None:
        self.accept() if accepted else self.reject()
