"""Dark theme from the design-system tokens (03-design-system.md)."""
QSS = """
* { font-size: 13px; }
QWidget { background: #161A23; color: #E8EAF0; }
QMainWindow, QDialog { background: #0F1219; }
QMenuBar, QMenu { background: #161A23; border: 1px solid #333A4A; }
QMenuBar::item:selected, QMenu::item:selected { background: #2A2F5C; }
QMenu::item:disabled { color: #6B7384; }
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
  background: #0F1219; border: 1px solid #333A4A; border-radius: 4px; padding: 4px 6px; }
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
QTreeWidget#sidebar { background: #0F1219; border-right: 1px solid #232837; }
QTreeWidget#sidebar::item { padding: 5px 4px; }
QTreeWidget#sidebar::item:hover { background: #1B2030; }
QTreeWidget#sidebar::item:selected { background: #2A2F5C; border-left: 3px solid #8B93FF; }
QTreeWidget::item { padding: 3px 2px; }
QTreeWidget::item:selected { background: #2A2F5C; color: #E8EAF0; }
QLabel#error { color: #FF8A80; } QLabel#warn { color: #F5B544; }
QLabel#ok { color: #5FD38D; } QLabel#muted { color: #B4BAC8; }
QGroupBox { border: 1px solid #333A4A; border-radius: 6px; margin-top: 10px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; color: #B4BAC8; }
QTableView { background: #0F1219; border: none; selection-background-color: transparent; }
QSplitter::handle { background: #232837; }
QSplitter::handle:hover { background: #8B93FF; }
#valuebox { background: #161A23; }
QPlainTextEdit { background: #0F1219; border: 1px solid #232837; }
#statusbar { background: #0F1219; border-top: 1px solid #232837; }
#statusbar QLabel { color: #B4BAC8; font-size: 12px; background: transparent; }
QLabel#readonly { border: 1px solid #F5B544; border-radius: 8px; padding: 1px 8px; color: #F5B544; font-size: 11px; font-weight: 600; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #333A4A; border-radius: 5px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #4A5268; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background: #333A4A; border-radius: 5px; min-width: 28px; }
QScrollBar::handle:horizontal:hover { background: #4A5268; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QListWidget#sidebar { background: #0F1219; border-right: 1px solid #232837; }
QListWidget#sidebar::item { padding: 8px 14px; }
QListWidget#sidebar::item:hover { background: #1B2030; }
QListWidget#sidebar::item:selected { background: #2A2F5C; border-left: 3px solid #8B93FF; }

QComboBox#sortCombo { min-width: 120px; }
QWidget#typeChipBar { background: transparent; }
QPushButton#typeChip { background: transparent; color: #B4BAC8; border: 1px solid #333A4A;
  border-radius: 12px; padding: 2px 10px; font-size: 12px; min-height: 20px; }
QPushButton#typeChip:hover { background: #1B2030; border-color: #4A5268; color: #E8EAF0; }
QPushButton#typeChip:focus { border: 2px solid #A5ABFF; padding: 1px 9px; }
QPushButton#typeChip:checked { font-weight: 600; }
QPushButton#typeChip[typ="string"]:checked { color:#7AA7FF; border-color:#7AA7FF; background: rgba(122,167,255,0.16); }
QPushButton#typeChip[typ="hash"]:checked   { color:#B79CFF; border-color:#B79CFF; background: rgba(183,156,255,0.16); }
QPushButton#typeChip[typ="list"]:checked   { color:#4FD1C5; border-color:#4FD1C5; background: rgba(79,209,197,0.16); }
QPushButton#typeChip[typ="set"]:checked    { color:#E6C34D; border-color:#E6C34D; background: rgba(230,195,77,0.16); }
QPushButton#typeChip[typ="zset"]:checked   { color:#F58BBE; border-color:#F58BBE; background: rgba(245,139,190,0.16); }
QPushButton#typeChip[typ="stream"]:checked { color:#FF9E64; border-color:#FF9E64; background: rgba(255,158,100,0.16); }
QPushButton#typeChip[typ="other"]:checked  { color:#9AA1B2; border-color:#9AA1B2; background: rgba(154,161,178,0.16); }
QPushButton#typeChip:checked:focus { border: 2px solid #A5ABFF; }
QPushButton#typeChip:disabled { color:#6B7384; border-color:#232837; }

QLabel#valueName { font-weight: 600; color: #E8EAF0; }
QLabel#valueType { border: 1px solid #4A5268; border-radius: 8px; padding: 1px 8px; font-size: 11px; font-weight: 600; color: #B4BAC8; }
QLabel#valueType[typ="string"] { color:#7AA7FF; border-color:#7AA7FF; }
QLabel#valueType[typ="hash"]   { color:#B79CFF; border-color:#B79CFF; }
QLabel#valueType[typ="list"]   { color:#4FD1C5; border-color:#4FD1C5; }
QLabel#valueType[typ="set"]    { color:#E6C34D; border-color:#E6C34D; }
QLabel#valueType[typ="zset"]   { color:#F58BBE; border-color:#F58BBE; }
QLabel#valueMsgTitle { font-size: 15px; font-weight: 600; color: #E8EAF0; }
QLabel#valueBanner { color: #F5B544; border: 1px solid #F5B544; border-radius: 4px; padding: 3px 8px; }
QLabel#valueBadges { color: #F5B544; font-size: 11px; font-weight: 600; }
QPushButton#segBtn { background: #1E232F; border: 1px solid #333A4A; color: #B4BAC8; padding: 3px 12px; min-height: 22px; border-radius: 0; }
QPushButton#segBtn[pos="first"] { border-top-left-radius: 4px; border-bottom-left-radius: 4px; }
QPushButton#segBtn[pos="last"] { border-top-right-radius: 4px; border-bottom-right-radius: 4px; }
QPushButton#segBtn[pos="alone"] { border-radius: 4px; }
QPushButton#segBtn:hover { background: #272D3B; color: #E8EAF0; }
QPushButton#segBtn:checked { background: #2A2F5C; color: #E8EAF0; border-color: #8B93FF; font-weight: 600; }
QPushButton#segBtn:focus { border: 2px solid #A5ABFF; padding: 2px 11px; }
QPushButton#segBtn:disabled { color: #6B7384; border-color: #232837; }
QToolButton#copyBtn { background: #1E232F; border: 1px solid #333A4A; color: #E8EAF0; padding: 3px 12px; min-height: 22px; border-radius: 4px; }
QToolButton#copyBtn:hover { background: #272D3B; }
QToolButton#copyBtn:focus { border: 2px solid #A5ABFF; }
QToolButton#copyBtn:disabled { color: #6B7384; }
QPushButton#pageBtn { background: #1E232F; border: 1px solid #333A4A; color: #E8EAF0; padding: 3px 12px; min-height: 22px; border-radius: 4px; }
QPushButton#pageBtn:hover { background: #272D3B; }
QPushButton#pageBtn:focus { border: 2px solid #A5ABFF; padding: 2px 11px; }
QPushButton#pageBtn:disabled { color: #6B7384; border-color: #232837; background: transparent; }
QLineEdit#filterEdit { min-width: 180px; max-width: 180px; padding: 3px 6px; font-size: 12px; }
QPlainTextEdit#valueEdit { border: none; padding: 8px; selection-background-color: #2A2F5C; selection-color: #E8EAF0; }
QTableWidget#pagedTable::item:hover { background: #232837; }

QTableWidget#pagedTable { alternate-background-color: #1B2030; }
QLabel#staleChip { color: #F5B544; border: 1px solid #F5B544; border-radius: 8px; padding: 1px 8px; font-size: 11px; font-weight: 600; }
QProgressBar#scanBar { background: #232837; border: none; border-radius: 3px; }
QProgressBar#scanBar::chunk { background: #8B93FF; border-radius: 3px; }

QLabel#freshLabel, QLabel#scanCaption { color: #B4BAC8; font-size: 12px; }
QLabel#scanCaption { padding: 3px 8px; background: #0F1219; border-top: 1px solid #232837; }
QLabel#freshLabel[stale="true"], QLabel#scanCaption[stale="true"] { color: #F5B544; }
QLabel#notice { color: #5FD38D; font-size: 12px; }

QWidget#reconnectBanner { background: #161A23; border-left: 3px solid #F5B544; }
QWidget#reconnectBanner[kind="error"] { border-left-color: #FF8A80; }
QWidget#reconnectBanner[kind="ok"] { border-left-color: #4ADE80; }
QLabel#warnText { color: #F5B544; }
QLabel#errText { color: #FF8A80; }
"""
