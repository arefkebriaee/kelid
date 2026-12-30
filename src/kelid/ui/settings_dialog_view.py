"""Qt view of the Settings window: a page list on the left, the page on the right. Only gets/sets widgets."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from kelid.ui import theme
from kelid.ui.layout import style_combo
from kelid.ui.safe_text import plain_labels
from kelid.ui.settings_dialog_presenter import KeyPageForm

PAGE_LIST_W = 160


class SettingsDialogView(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.presenter = None
        self.setModal(True)
        self.setWindowTitle("Settings")
        self.setMinimumSize(*theme.MIN_SETTINGS_DIALOG)

        self.pages = QListWidget(objectName="sidebar")
        self.pages.setAccessibleName("Settings pages")
        self.pages.setFixedWidth(PAGE_LIST_W)
        self.stack = QStackedWidget()

        self.separator = QLineEdit(objectName="shortEdit")
        self.separator.setAccessibleName("Key separator")
        self.separator.setFixedWidth(theme.W_SHORT)
        separator_hint = QLabel("Splits a key name into folders. With “:”, user:1 is under the folder user. "
                                "Each character you type is a separator.", wordWrap=True, objectName="muted")
        self.last_part = QCheckBox("Show only the last part of a key name")
        self.fold = style_combo(QComboBox())
        self.fold.setAccessibleName("Max fold level")
        self.scan_count = QLineEdit(objectName="shortEdit")
        self.scan_count.setAccessibleName("Keys per SCAN")
        self.scan_count.setFixedWidth(theme.W_SHORT)
        scan_hint = QLabel("How many keys Kelid asks the server for at a time.", wordWrap=True, objectName="muted")

        key_page = QWidget()
        form = QFormLayout(key_page)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(theme.GAP_L)
        form.setVerticalSpacing(theme.GAP_M)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        form.addRow("Key separator", self.separator)
        form.addRow(separator_hint)
        form.addRow(self.last_part)
        form.addRow("Max fold level", self.fold)
        form.addRow("Keys per SCAN", self.scan_count)
        form.addRow(scan_hint)
        self.pages.addItem("Key browser")
        self.stack.addWidget(key_page)
        self.pages.setCurrentRow(0)
        self.pages.currentRowChanged.connect(self.stack.setCurrentIndex)

        self.problem = QLabel(wordWrap=True, objectName="error")
        self.reset_btn = QPushButton("Reset page")
        self.cancel_btn = QPushButton("Cancel")
        self.save_btn = QPushButton("Save", objectName="primary")
        self.save_btn.setDefault(True)

        top = QHBoxLayout()
        top.setSpacing(theme.GAP_L)
        top.addWidget(self.pages)
        top.addWidget(self.stack, 1)
        buttons = QHBoxLayout()
        buttons.addWidget(self.reset_btn)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.save_btn)
        root = QVBoxLayout(self)
        root.setContentsMargins(*(theme.MARGIN_DIALOG,) * 4)
        root.setSpacing(theme.GAP_L)
        root.addLayout(top, 1)
        root.addWidget(self.problem)
        root.addLayout(buttons)

        self.reset_btn.clicked.connect(lambda: self.presenter.on_reset_page())
        self.cancel_btn.clicked.connect(lambda: self.presenter.on_cancel())
        self.save_btn.clicked.connect(lambda: self.presenter.on_save())
        plain_labels(self)

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    # ---- view API used by the presenter -----------------------------------
    def set_fold_choices(self, choices: list[tuple[str, int]]) -> None:
        self.fold.clear()
        for label, value in choices:
            self.fold.addItem(label, value)

    def set_key_page(self, form: KeyPageForm) -> None:
        self.separator.setText(form.separator)
        self.last_part.setChecked(form.last_part_only)
        self.fold.setCurrentIndex(max(0, self.fold.findData(form.max_fold_level)))
        self.scan_count.setText(form.scan_count)

    def get_key_page(self) -> KeyPageForm:
        return KeyPageForm(self.separator.text(), self.last_part.isChecked(), self.fold.currentData(),
                           self.scan_count.text())

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def close_dialog(self, accepted: bool) -> None:
        self.accept() if accepted else self.reject()
