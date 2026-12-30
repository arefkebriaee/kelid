"""Qt view of the Settings window: a page list on the left, the page on the right. Only gets/sets widgets."""
from __future__ import annotations

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from kelid.ui import theme
from kelid.ui.layout import style_combo
from kelid.ui.safe_text import plain_labels
from kelid.ui.settings_dialog_presenter import PAGES, SettingsForm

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

        self.rows_per_page = self._short("Rows per page")
        self.history_size = self._short("History size")
        general_page, form = self._page()
        form.addRow("Rows per page", self.rows_per_page)
        form.addRow(self._hint("Members of a hash, list, set or sorted set shown at a time."))
        form.addRow("History size", self.history_size)
        form.addRow(self._hint("Console commands remembered for each server."))

        self.separator = self._short("Key separator")
        self.last_part = QCheckBox("Show only the last part of a key name")
        self.fold = style_combo(QComboBox())
        self.fold.setAccessibleName("Max fold level")
        self.scan_count = self._short("Keys per SCAN")
        key_page, form = self._page()
        form.addRow("Key separator", self.separator)
        form.addRow(self._hint("Splits a key name into folders. With “:”, user:1 is under the folder user. "
                               "Each character you type is a separator."))
        form.addRow(self.last_part)
        form.addRow("Max fold level", self.fold)
        form.addRow("Keys per SCAN", self.scan_count)
        form.addRow(self._hint("How many keys Kelid asks the server for at a time."))

        self.font_family = style_combo(QComboBox())
        self.font_family.setAccessibleName("Value font")
        self.font_family.addItem("System monospace", "")
        for family in QFontDatabase.families():
            if QFontDatabase.isFixedPitch(family):
                self.font_family.addItem(family, family)
        self.font_size = self._short("Value font size")
        self.json_view = QCheckBox("Open JSON values in the JSON view")
        self.decode_escapes = QCheckBox("Show \\uXXXX escapes as characters in the JSON view")
        editor_page, form = self._page()
        form.addRow("Value font", self.font_family)
        form.addRow("Font size", self.font_size)
        form.addRow(self.json_view)
        form.addRow(self.decode_escapes)
        form.addRow(self._hint("Display only: stored values are never changed."))

        self._keys = list(PAGES)
        for title, page in (("General", general_page), ("Key browser", key_page), ("Editor", editor_page)):
            self.pages.addItem(title)
            self.stack.addWidget(page)
        self.pages.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.pages.setCurrentRow(0)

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

    @staticmethod
    def _short(name: str) -> QLineEdit:
        box = QLineEdit(objectName="shortEdit")
        box.setAccessibleName(name)
        box.setFixedWidth(theme.W_SHORT)
        return box

    @staticmethod
    def _hint(text: str) -> QLabel:
        return QLabel(text, wordWrap=True, objectName="muted")

    @staticmethod
    def _page() -> tuple[QWidget, QFormLayout]:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(theme.GAP_L)
        form.setVerticalSpacing(theme.GAP_M)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        return page, form

    def set_presenter(self, presenter) -> None:
        self.presenter = presenter

    # ---- view API used by the presenter -----------------------------------
    def set_fold_choices(self, choices: list[tuple[str, int]]) -> None:
        self.fold.clear()
        for label, value in choices:
            self.fold.addItem(label, value)

    def set_form(self, form: SettingsForm) -> None:
        self.rows_per_page.setText(form.rows_per_page)
        self.history_size.setText(form.history_size)
        self.separator.setText(form.separator)
        self.last_part.setChecked(form.last_part_only)
        self.fold.setCurrentIndex(max(0, self.fold.findData(form.max_fold_level)))
        self.scan_count.setText(form.scan_count)
        if form.font and self.font_family.findData(form.font) < 0:      # saved on another computer: keep it
            self.font_family.addItem(f"{form.font} (not installed)", form.font)
        self.font_family.setCurrentIndex(max(0, self.font_family.findData(form.font)))
        self.font_size.setText(form.font_size)
        self.json_view.setChecked(form.json_view)
        self.decode_escapes.setChecked(form.decode_escapes)

    def get_form(self) -> SettingsForm:
        return SettingsForm(self.rows_per_page.text(), self.history_size.text(), self.separator.text(),
                            self.last_part.isChecked(), self.fold.currentData(), self.scan_count.text(),
                            self.font_family.currentData(), self.font_size.text(), self.json_view.isChecked(),
                            self.decode_escapes.isChecked())

    def current_page(self) -> str:
        return self._keys[self.pages.currentRow()]

    def show_page(self, page: str) -> None:
        self.pages.setCurrentRow(self._keys.index(page))

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def close_dialog(self, accepted: bool) -> None:
        self.accept() if accepted else self.reject()
