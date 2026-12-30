"""Dark theme built from the design-system tokens (03-design-system.md, section 3 and 5.2).

Sizes, radii and gaps are named constants here; ``QSS`` is a template filled from them, so a value is
changed in one place. QSS ``min-height``/``min-width`` describe the *content box*, so every control
declares ``min-height = H - 2 * border`` and no vertical padding: heights are then deterministic.
A focus state widens the border from 1 px to 2 px and takes the extra pixel back from the
content box, so nothing shifts when focus moves.
"""
from __future__ import annotations

from pathlib import Path
from string import Template

# ---- shape ---------------------------------------------------------------------------------
R_CONTROL = 8          # buttons, inputs, combos, menus, tooltips, list-item highlights
R_CONTAINER = 12       # cards, group boxes, banners
# pills are fully round: radius = height / 2

# ---- sizes (outer pixels) ------------------------------------------------------------------
H_CONTROL = 32         # QPushButton, QToolButton, QLineEdit, QComboBox, QSpinBox
H_CHIP = 28            # type filter chips
H_BADGE = 22           # read-only, stale, value-type and environment pills
ROW = 32               # tree, table and list rows
ROW_SIDEBAR = 36
HEADER_H = 32          # table header
STATUSBAR_H = 48       # a 32 px button plus 8 px above and below
HANDLE_W = 8           # splitter handles (transparent, a hover colour marks the drag target)
SCROLL_W = 12

# minimum widths (outer pixels)
W_BUTTON = 72
W_SEG = 64
W_CHIP = 48
W_BADGE = 40
W_PATTERN = 200
W_FILTER = 120
W_FIELD = 240
W_COMBO = 96
W_SORT = 120

# ---- spacing (4 px scale) ------------------------------------------------------------------
GAP_S, GAP_M, GAP_L = 8, 12, 16
MARGIN_PANEL = 16
MARGIN_DIALOG = 24
CARD_PAD = 4           # keeps square children inside a rounded card's curve

# ---- padding -------------------------------------------------------------------------------
PAD_BUTTON = 14
PAD_INPUT = 10
PAD_CHIP = 12
PAD_SEG = 12
W_SHORT = 80
PAD_BADGE = 10

# ---- minimum window / pane sizes -----------------------------------------------------------
MIN_WINDOW = (960, 600)
MIN_SIDEBAR_W = 220
MIN_KEYS_W, MIN_KEYS_H = 280, 240
MIN_VALUE_W, MIN_VALUE_H = 424, 280
MIN_LOG_W, MIN_LOG_H = 400, 120
MIN_SERVER_DIALOG = (640, 520)
MIN_GUIDE_DIALOG = (720, 480)
MIN_CONFIRM_DIALOG = (560, 420)
MIN_CONFLICT_DIALOG = (760, 380)
MIN_EDIT_DIALOG = (640, 440)
MIN_PROMPT_DIALOG = (480, 220)
MIN_DATABASES_DIALOG = (420, 420)
MIN_SETTINGS_DIALOG = (640, 520)
MIN_SHORTCUTS_DIALOG = (560, 520)
MIN_BULK_DIALOG = (640, 480)
MIN_CONSOLE_WINDOW = (640, 400)
MIN_PUBSUB_WINDOW = (720, 480)
MIN_UPDATE_DIALOG = (520, 360)

CHECK_ICON = (Path(__file__).parent / "assets" / "check.svg").as_posix()
CHEVRON_ICON = (Path(__file__).parent / "assets" / "chevron.svg").as_posix()


def _focus(h: int, pad: int) -> str:
    """Body of a 2 px focus state that keeps the control's outer size."""
    return f"border: 2px solid #A5ABFF; min-height: {h - 4}px; padding: 0 {pad - 1}px;"


def _tokens() -> dict[str, str]:
    t = {
        "R_CONTROL": R_CONTROL, "R_CONTAINER": R_CONTAINER,
        "H_BOX": H_CONTROL - 2, "H_BOX_FOCUS": H_CONTROL - 4,
        "PAD_BUTTON": PAD_BUTTON, "PAD_BUTTON_F": PAD_BUTTON - 1,
        "PAD_INPUT": PAD_INPUT, "PAD_ITEM": PAD_INPUT - 7, "PAD_INPUT_F": PAD_INPUT - 1,
        "BTN_MIN": W_BUTTON - 2 * PAD_BUTTON - 2, "SEG_MIN": W_SEG - 2 * PAD_SEG - 2, "PAD_SEG": PAD_SEG, "PAD_SEG_F": PAD_SEG - 1, "SHORT_MIN": W_SHORT - 2 * PAD_INPUT - 2,
        "FIELD_MIN": W_FIELD - 2 * PAD_INPUT - 2, "PATTERN_MIN": W_PATTERN - 2 * PAD_INPUT - 2,
        "FILTER_MIN": W_FILTER - 2 * PAD_INPUT - 2, "COMBO_MIN": W_COMBO - 2 * PAD_INPUT - 2 - 28,
        "SORT_MIN": W_SORT - 2 * PAD_INPUT - 2 - 28,
        "CHIP_BOX": H_CHIP - 2, "CHIP_BOX_FOCUS": H_CHIP - 4, "CHIP_R": H_CHIP // 2,
        "PAD_CHIP": PAD_CHIP, "PAD_CHIP_F": PAD_CHIP - 1, "CHIP_MIN": W_CHIP - 2 * PAD_CHIP - 2,
        "BADGE_BOX": H_BADGE - 2, "H_BADGE": H_BADGE, "BADGE_R": H_BADGE // 2, "PAD_BADGE": PAD_BADGE,
        "BADGE_MIN": W_BADGE - 2 * PAD_BADGE - 2,
        "ROW_BOX": ROW_SIDEBAR - 12, "HEADER_BOX": HEADER_H, "HANDLE_W": HANDLE_W,
        "SCROLL_W": SCROLL_W, "SCROLL_R": SCROLL_W // 2, "CARD_PAD": CARD_PAD,
        "CHECK": CHECK_ICON, "CHEVRON": CHEVRON_ICON,
    }
    return {k: str(v) for k, v in t.items()}


_TEMPLATE = Template("""
* { font-size: 13px; }
QWidget { background: #161A23; color: #E8EAF0; }
QMainWindow { background: #0F1219; }
QDialog { background: #161A23; }
QLabel, QCheckBox, QGroupBox { background: transparent; }
QToolTip { background: #1E232F; color: #E8EAF0; border: 1px solid #4A5268; border-radius: ${R_CONTROL}px; padding: 4px 8px; }

QMenuBar { background: #161A23; border-bottom: 1px solid #232837; padding: 2px 4px; }
QMenuBar::item { padding: 4px 10px; border-radius: 6px; background: transparent; }
QMenuBar::item:selected { background: #2A2F5C; }
QMenu { background: #161A23; border: 1px solid #4A5268; border-radius: ${R_CONTROL}px; padding: 4px; }
QMenu::item { padding: 6px 16px; border-radius: 6px; min-height: 20px; }
QMenu::item:selected { background: #2A2F5C; }
QMenu::item:disabled { color: #6B7384; }
QMenu::separator { height: 1px; background: #333A4A; margin: 4px 8px; }

/* ---- inputs ---- */
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
  background: #0F1219; border: 1px solid #7A8397; border-radius: ${R_CONTROL}px; padding: 0 ${PAD_INPUT}px;
  placeholder-text-color: #9AA1B2; }
QLineEdit, QComboBox, QSpinBox { min-height: ${H_BOX}px; }
QPlainTextEdit { padding: 6px ${PAD_INPUT}px; min-height: 56px; min-width: 160px; }
QLineEdit { min-width: ${FIELD_MIN}px; }
QLineEdit#patternEdit { min-width: ${PATTERN_MIN}px; }
QLineEdit#shortEdit { min-width: ${SHORT_MIN}px; }
QLineEdit#filterEdit { min-width: ${FILTER_MIN}px; }
QComboBox { min-width: ${COMBO_MIN}px; }
QComboBox#sortCombo { min-width: ${SORT_MIN}px; }
QComboBox::drop-down { border: none; width: 28px; }
QComboBox::down-arrow { image: url(${CHEVRON}); width: 12px; height: 12px; }
QComboBox QAbstractItemView { background: #1E232F; border: 1px solid #4A5268; border-radius: ${R_CONTROL}px;
  padding: 4px; outline: 0; selection-background-color: #2A2F5C; selection-color: #E8EAF0; }
QComboBox QAbstractItemView::item { min-height: 28px; padding: 0 ${PAD_ITEM}px; border-radius: 6px; background: transparent; color: #E8EAF0; }
QComboBox QAbstractItemView::item:hover { background: #272D3B; }
QComboBox QAbstractItemView::item:selected { background: #2A2F5C; color: #E8EAF0; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 2px solid #A5ABFF; min-height: ${H_BOX_FOCUS}px; padding: 0 ${PAD_INPUT_F}px; }
QPlainTextEdit:focus { border: 2px solid #A5ABFF; padding: 5px ${PAD_INPUT_F}px; }
QLineEdit:disabled, QComboBox:disabled { color: #6B7384; border-color: #333A4A; }
QLineEdit[invalid="true"] { border: 2px solid #FF8A80; min-height: ${H_BOX_FOCUS}px; padding: 0 ${PAD_INPUT_F}px; }

/* ---- buttons: one shape for every button family ---- */
QPushButton {
  background: #1E232F; border: 1px solid #7A8397; border-radius: ${R_CONTROL}px;
  padding: 0 ${PAD_BUTTON}px; min-height: ${H_BOX}px; min-width: ${BTN_MIN}px; }
QPushButton:hover { background: #272D3B; }
QPushButton:pressed { background: #333A4A; }
QPushButton:focus { border: 2px solid #A5ABFF; min-height: ${H_BOX_FOCUS}px; padding: 0 ${PAD_BUTTON_F}px; }
QPushButton:disabled { color: #6B7384; border-color: #333A4A; background: transparent; }
QPushButton::menu-indicator { image: none; width: 0; }
QPushButton#primary { background: #8B93FF; color: #0F1219; border: 1px solid #8B93FF; }
QPushButton#primary:hover { background: #A5ABFF; border-color: #A5ABFF; }
QPushButton#primary:pressed { background: #7C84F0; }
QPushButton#primary:focus { border: 2px solid #FFFFFF; min-height: ${H_BOX_FOCUS}px; padding: 0 ${PAD_BUTTON_F}px; }
QPushButton#primary:disabled { background: #333A4A; color: #9AA1B2; border-color: #333A4A; }
QPushButton#segBtn { min-width: ${SEG_MIN}px; padding: 0 ${PAD_SEG}px; }
QPushButton#segBtn:focus { padding: 0 ${PAD_SEG_F}px; }
QPushButton#segBtn:checked { background: #2A2F5C; border-color: #8B93FF; font-weight: 600; }
QPushButton#segBtn:checked:disabled { color: #9AA1B2; }

QPushButton#typeChip { background: transparent; color: #B4BAC8; border: 1px solid #7A8397;
  border-radius: ${CHIP_R}px; padding: 0 ${PAD_CHIP}px; font-size: 12px; min-height: ${CHIP_BOX}px; min-width: ${CHIP_MIN}px; }
QPushButton#typeChip:hover { background: #1B2030; border-color: #9AA1B2; color: #E8EAF0; }
QPushButton#typeChip:focus { border: 2px solid #A5ABFF; padding: 0 ${PAD_CHIP_F}px; min-height: ${CHIP_BOX_FOCUS}px; }
QPushButton#typeChip:checked { font-weight: 600; }
QPushButton#typeChip[typ="string"]:checked { color:#7AA7FF; border-color:#7AA7FF; background: rgba(122,167,255,0.16); }
QPushButton#typeChip[typ="hash"]:checked   { color:#B79CFF; border-color:#B79CFF; background: rgba(183,156,255,0.16); }
QPushButton#typeChip[typ="list"]:checked   { color:#4FD1C5; border-color:#4FD1C5; background: rgba(79,209,197,0.16); }
QPushButton#typeChip[typ="set"]:checked    { color:#E6C34D; border-color:#E6C34D; background: rgba(230,195,77,0.16); }
QPushButton#typeChip[typ="zset"]:checked   { color:#F58BBE; border-color:#F58BBE; background: rgba(245,139,190,0.16); }
QPushButton#typeChip[typ="stream"]:checked { color:#FF9E64; border-color:#FF9E64; background: rgba(255,158,100,0.16); }
QPushButton#typeChip[typ="other"]:checked  { color:#9AA1B2; border-color:#9AA1B2; background: rgba(154,161,178,0.16); }
QPushButton#typeChip:checked:focus { border: 2px solid #A5ABFF; }
QPushButton#typeChip:disabled { color:#6B7384; border-color:#333A4A; }

/* ---- checkboxes ---- */
QCheckBox { spacing: 8px; min-height: 28px; }
QCheckBox::indicator { width: 16px; height: 16px; border: 2px solid #7A8397; border-radius: 5px; background: #0F1219; }
QCheckBox::indicator:checked { background: #8B93FF; border-color: #8B93FF; image: url(${CHECK}); }
QCheckBox::indicator:focus { border-color: #A5ABFF; }
QCheckBox::indicator:disabled { border-color: #333A4A; }

/* ---- lists, trees, tables ---- */
QListWidget { background: #161A23; border: none; outline: 0; }
QTreeWidget { background: #161A23; border: none; outline: 0; }
QTreeWidget::item { padding: 6px 4px; border-radius: 6px; }
QTreeWidget::branch { background: transparent; }
QTreeWidget::branch:selected { background: transparent; }
QTreeWidget::item:selected { background: #2A2F5C; color: #E8EAF0; }
QTreeWidget#sidebar, QListWidget#sidebar { background: #0F1219; border-right: 1px solid #232837; }
QTreeWidget#sidebar::item, QListWidget#sidebar::item { padding: 4px 8px; margin: 2px 8px; border: 1px solid transparent; border-radius: ${R_CONTROL}px; }
QTreeWidget#sidebar::item:hover, QListWidget#sidebar::item:hover { background: #1B2030; }
QTreeWidget#sidebar::item:selected, QListWidget#sidebar::item:selected { background: #2A2F5C; border: 1px solid #8B93FF; }
QTreeWidget#sidebar::branch, QTreeWidget#sidebar::branch:selected, QTreeWidget#sidebar::branch:hover { background: #0F1219; }
QTreeWidget#sidebar { selection-background-color: transparent; }
QTreeWidget#sidebar:focus, QListWidget#sidebar:focus { border-right: 1px solid #232837; }
QTableWidget, QTableView { background: transparent; border: none; gridline-color: #232837;
  selection-background-color: #2A2F5C; selection-color: #E8EAF0; }
QTableView { selection-background-color: transparent; }
QTableWidget::item { padding: 0 8px; }
QTableWidget::item:focus { border: 1px solid #A5ABFF; }
QTableView#pubsubTable { selection-background-color: #2A2F5C; }
QTableView#pubsubTable::item { padding: 0 8px; }
QHeaderView { background: transparent; }
QHeaderView::section { background: #1B2030; color: #B4BAC8; border: none; border-right: 1px solid #232837;
  padding: 0 ${PAD_INPUT}px; min-height: ${HEADER_BOX}px; }
QTableWidget#pagedTable { alternate-background-color: #1B2030; }
QTableWidget#pagedTable::item:hover { background: #232837; }

/* ---- containers ---- */
QFrame#card { background: #0F1219; border: 1px solid #333A4A; border-radius: ${R_CONTAINER}px; }
QGroupBox { border: 1px solid #333A4A; border-radius: ${R_CONTAINER}px; margin-top: 12px; padding: 18px 12px 8px 12px; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 14px; padding: 0 6px; color: #B4BAC8; background: #161A23; }
QScrollArea#formScroll, QScrollArea#formScroll > QWidget > QWidget { background: transparent; border: none; }
QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: #333A4A; }
QSplitter::handle:pressed { background: #8B93FF; }
#valuebox { background: #161A23; }
QPlainTextEdit#valueEdit { border: none; border-radius: ${R_CONTROL}px; padding: 8px; background: transparent;
  selection-background-color: #2A2F5C; selection-color: #E8EAF0; }
#statusbar { background: #0F1219; border-top: 1px solid #232837; }
#statusbar QLabel { color: #B4BAC8; font-size: 12px; background: transparent; }

/* ---- scrollbars ---- */
QScrollBar:vertical { background: transparent; width: ${SCROLL_W}px; margin: 0; }
QScrollBar::handle:vertical { background: #5E667A; border-radius: ${SCROLL_R}px; min-height: 32px; margin: 2px; }
QScrollBar::handle:vertical:hover { background: #8A91A0; }
QScrollBar:horizontal { background: transparent; height: ${SCROLL_W}px; margin: 0; }
QScrollBar::handle:horizontal { background: #5E667A; border-radius: ${SCROLL_R}px; min-width: 32px; margin: 2px; }
QScrollBar::handle:horizontal:hover { background: #8A91A0; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---- labels and pills ---- */
QFrame#updateBanner { background: #2A2438; border-bottom: 1px solid #4A5268; }
QLabel#error { color: #FF8A80; } QLabel#warn { color: #F5B544; }
QLabel#ok { color: #5FD38D; } QLabel#muted { color: #B4BAC8; }
QLabel#warnText { color: #F5B544; } QLabel#errText { color: #FF8A80; }
QLabel#valueName { font-weight: 600; color: #E8EAF0; }
QLabel#valueMsgTitle { font-size: 15px; font-weight: 600; color: #E8EAF0; }
QLabel#valueBadges { color: #F5B544; font-size: 11px; font-weight: 600; }
QLabel#valueBanner { color: #F5B544; border: 1px solid #F5B544; border-radius: ${R_CONTROL}px; padding: 6px 10px; }
QLabel#readonly, QLabel#staleChip, QLabel#valueType, QLabel#envPill {
  border: 1px solid #F5B544; border-radius: ${BADGE_R}px; padding: 0 ${PAD_BADGE}px;
  min-height: ${BADGE_BOX}px; min-width: ${BADGE_MIN}px; font-size: 11px; font-weight: 600; color: #F5B544; }
QLabel#readonly[writing="true"] { color: #FF8A8A; border-color: #FF8A8A; }
QLabel#valueType { border-color: #4A5268; color: #B4BAC8; }
QLabel#valueType[typ="string"] { color:#7AA7FF; border-color:#7AA7FF; }
QLabel#valueType[typ="hash"]   { color:#B79CFF; border-color:#B79CFF; }
QLabel#valueType[typ="list"]   { color:#4FD1C5; border-color:#4FD1C5; }
QLabel#valueType[typ="set"]    { color:#E6C34D; border-color:#E6C34D; }
QLabel#valueType[typ="zset"]   { color:#F58BBE; border-color:#F58BBE; }
QLabel#envPill { border: none; color: #FFFFFF; font-weight: 700; min-height: ${H_BADGE}px; }
QLabel#freshLabel, QLabel#scanCaption { color: #B4BAC8; font-size: 12px; }
QLabel#scanCaption { padding: 4px ${PAD_BUTTON}px; min-height: 20px; background: transparent; border-top: 1px solid #232837; }
QLabel#freshLabel[stale="true"], QLabel#scanCaption[stale="true"] { color: #F5B544; }
QLabel#notice { color: #5FD38D; font-size: 12px; }
QProgressBar#scanBar { background: #232837; border: none; border-radius: 3px; }
QProgressBar#scanBar::chunk { background: #8B93FF; border-radius: 3px; }

QWidget#reconnectBanner { background: #1B2030; border: 1px solid #F5B544; border-radius: ${R_CONTAINER}px; }
QWidget#reconnectBanner[kind="error"] { border-color: #FF8A80; }
QWidget#reconnectBanner[kind="ok"] { border-color: #4ADE80; }
QWidget#reconnectBanner QLabel { background: transparent; }
""")

QSS = _TEMPLATE.substitute({**_tokens(), "HEADER_BOX": str(HEADER_H)})
