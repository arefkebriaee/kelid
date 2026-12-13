"""Dark theme from the design-system tokens (03-design-system.md)."""
QSS = """
* { font-size: 13px; }
QWidget { background: #161A23; color: #E8EAF0; }
QMainWindow, QDialog { background: #0F1219; }
QMenuBar, QMenu { background: #161A23; border: 1px solid #333A4A; }
QMenuBar::item:selected, QMenu::item:selected { background: #2A2F5C; }
QMenu::item:disabled { color: #6B7384; }
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
  background: #0B0D13; border: 1px solid #333A4A; border-radius: 4px; padding: 4px 6px; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 2px solid #A5ABFF; }
QLineEdit:disabled, QComboBox:disabled { color: #6B7384; }
QLineEdit[invalid="true"] { border: 2px solid #FF8A80; }
QPushButton { background: #1E232F; border: 1px solid #7A8397; border-radius: 4px; padding: 5px 14px; }
QPushButton:hover { background: #272D3B; }
QPushButton:disabled { color: #6B7384; border-color: #333A4A; }
QPushButton#primary { background: #8B93FF; color: #0F1219; border: 1px solid #8B93FF; }
QPushButton#primary:disabled { background: #333A4A; color: #6B7384; }
QListWidget { background: #161A23; border: none; outline: 0; }
QListWidget::item:selected { background: #2A2F5C; }
QTableWidget { background: #161A23; border: 1px solid #2A2F3C; gridline-color: #232837; selection-background-color: #2A2F5C; selection-color: #E8EAF0; }
QHeaderView::section { background: #1B2030; color: #9AA1B2; border: none; border-right: 1px solid #232837; padding: 4px 8px; }
QTreeWidget { background: #161A23; border: none; outline: 0; }
QTreeWidget::item { padding: 3px 2px; }
QTreeWidget::item:selected { background: #2A2F5C; color: #E8EAF0; }
QLabel#error { color: #FF8A80; } QLabel#warn { color: #F5B544; }
QLabel#ok { color: #5FD38D; } QLabel#muted { color: #B4BAC8; }
QGroupBox { border: 1px solid #333A4A; border-radius: 6px; margin-top: 10px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; color: #B4BAC8; }
"""
