"""Size, shape and spacing contract for every view (design system 5.2, 3.8; see ui/theme.py).

Builds the real views with the real stylesheet at their minimum window size and checks each visible
widget against one table. A widget type that is not in the table fails, so new controls must be
added to the contract on purpose.
"""
import re

import pytest
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox,
                               QSplitter, QStyledItemDelegate, QTableView, QToolButton, QWidget)

from kelid.ui import theme
from kelid.ui.add_entry_dialog_view import AddEntryDialogView
from kelid.ui.publish_dialog_view import PublishDialogView
from kelid.ui.browser_view import BrowserView
from kelid.ui.command_log_view import CommandLogView
from kelid.ui.confirm_dialog_view import ConfirmDialogView
from kelid.ui.prompt_dialog_view import PromptDialogView
from kelid.ui.pubsub_view import PubSubView
from kelid.ui.conflict_dialog_view import ConflictDialogView
from kelid.ui.edit_dialog_view import EditDialogView
from kelid.ui.guide_view import GuideView
from kelid.ui.main_window_presenter import ServerRow
from kelid.ui.main_window_view import MainWindowView
from kelid.ui.server_dialog_view import ServerDialogView
from kelid.ui.settings_dialog_view import SettingsDialogView
from kelid.ui.shortcuts_dialog_presenter import ShortcutsDialogPresenter
from kelid.ui.shortcuts_dialog_view import ShortcutsDialogView
from kelid.ui.update_banner_view import UpdateBannerView
from kelid.ui.update_dialog_view import UpdateDialogView

T = theme

# (min width, exact height) per class and objectName. None = no constraint on that axis.
BUTTONS = {
    "": (T.W_BUTTON, T.H_CONTROL), "primary": (T.W_BUTTON, T.H_CONTROL),
    "segBtn": (T.W_SEG, T.H_CONTROL), "pageBtn": (T.W_BUTTON, T.H_CONTROL), "copyBtn": (T.W_BUTTON, T.H_CONTROL),
    "typeChip": (T.W_CHIP, T.H_CHIP),
}
INPUTS = {
    "": (T.W_FIELD, T.H_CONTROL), "patternEdit": (T.W_PATTERN, T.H_CONTROL), "shortEdit": (T.W_SHORT, T.H_CONTROL), "filterEdit": (T.W_FILTER, T.H_CONTROL),
}
COMBOS = {"": (T.W_COMBO, T.H_CONTROL), "sortCombo": (T.W_SORT, T.H_CONTROL), "encodingCombo": (T.W_COMBO, T.H_CONTROL)}
PILLS = {"readonly": T.H_BADGE, "staleChip": T.H_BADGE, "valueType": T.H_BADGE, "envPill": T.H_BADGE}


class P:
    def __getattr__(self, name):
        return lambda *a, **k: None


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(T.QSS)
    return a


def _main(app):
    w = MainWindowView()
    w.set_presenter(P())
    w.show_servers([ServerRow("a", "local", "127.0.0.1:6391  DB 0", "dev", "#4ADE80", "DEV"),
                    ServerRow("b", "stage", "10.0.0.2:6379  DB 0", "stage", "#F5B544", "STAGE")])
    w.set_server_state("a", "connected", "Connected")
    w.show_databases("a", [(0, 1200), (2, 24)], 0)
    bv = BrowserView()
    bv.set_presenter(P())
    bv.set_identity("stage", "stage", "#F5B544", "10.0.0.2:6379", False)
    bv.set_connection_state("connected", "Connected")
    bv.add_keys([f"user:{i}".encode() for i in range(30)], ["hash"] * 30, [-1] * 30)
    bv.finish_keys("alpha", [])
    bv.set_stale(True, "Stale · 14:03")
    vp0 = bv.value_panel
    bv.log_view.set_toggle_text("Command log · 10,000")
    bv.info_label.setText("Redis 8.6.3  RESP3  ·  DB 0")
    bv.progress_label.setText("Loaded 6,664 keys of ~6,669")
    bv.selected_label.setText("ADMIN:FEATURE_STATUS  hash  no TTL")
    vp = bv.value_panel
    vp.show_header("user:1", "hash", "no TTL  ·  3 fields")
    vp.set_controls(["raw", "text", "hex", "json"], "json", "utf-8", False, True)
    vp.set_json_options(True, False)
    vp.show_table(["field", "value"], [["a", "1"], ["b", "2"]], False)
    vp.set_footer("2 fields", [], "Load more")
    vp.set_filter_visible(True)
    vp.set_pager(True)
    vp.set_edit_state(True, True, "")
    vp.set_collection_actions(True, True, True, "", "member")        # worst case: Add field, Delete, Edit and Reload in one row
    w.add_panel("b", bv)
    w.show_panel("b")
    bv.log_view.set_visible(True)
    w.resize(*T.MIN_WINDOW)
    return w


def _views(app):
    out = {}
    out["main@min"] = _main(app)
    wide = _main(app)
    wide.resize(1100, 680)
    out["main@1100"] = wide
    d = ServerDialogView()
    d.set_presenter(P())
    d.resize(*T.MIN_SERVER_DIALOG)
    out["server_dialog"] = d
    st = SettingsDialogView()
    st.set_presenter(P())
    st.set_fold_choices([("Unlimited", 0)])
    st.show_problem("Keys per SCAN must be a number from 100 to 10,000.")
    st.show_page("editor")
    st.resize(*T.MIN_SETTINGS_DIALOG)
    out["settings"] = st
    sc = ShortcutsDialogView()
    sc.set_presenter(ShortcutsDialogPresenter(sc))
    sc.resize(*T.MIN_SHORTCUTS_DIALOG)
    out["shortcuts"] = sc
    g = GuideView()
    g.set_presenter(P())
    g.set_topics(["Start", "Shortcuts"])
    g.resize(*T.MIN_GUIDE_DIALOG)
    out["guide"] = g
    ps = PubSubView()
    ps.set_presenter(P())
    ps.stop_timer()
    ps.set_identity("Pub/Sub · stage", "stage", "#F5B544")
    ps.show_subscriptions(["channel  orders", "pattern  user:*"], 0)
    ps.set_pattern_choices(["Pattern: all", "Channel subscriptions only", "user:*"], 0)
    ps.set_banner("Connection lost. Messages published now are not received and cannot be counted.", "Resubscribe")
    ps.set_overlay("No messages match these filters.", True)
    ps.show_detail("orders · channel subscription", "x", "text")
    ps.resize(*T.MIN_PUBSUB_WINDOW)
    out["pubsub"] = ps
    c = CommandLogView()
    c.set_presenter(P())
    c.resize(T.MIN_LOG_W, 260)
    c.set_visible(True)
    out["command_log"] = c
    cf = ConfirmDialogView()
    cf.set_presenter(P())
    cf.set_content("Review", "body", ["SET k v"], "Save", False)
    cf.set_skip_option("Do not show this preview again for this server")
    cf.set_typed_prompt('Type "x" to confirm')
    cf.resize(*T.MIN_CONFIRM_DIALOG)
    out["confirm"] = cf
    pr = PromptDialogView()
    pr.set_presenter(P())
    pr.set_content("Set expiry", "When should it expire?", "Expiry", "90", "Continue")
    pr.show_problem("Not understood.")
    pr.resize(*T.MIN_PROMPT_DIALOG)
    out["prompt"] = pr
    cl = ConflictDialogView()
    cl.set_presenter(P())
    cl.set_content("k", "a", "b", "c")
    cl.resize(*T.MIN_CONFLICT_DIALOG)
    out["conflict"] = cl
    ed = EditDialogView()
    ed.set_presenter(P())
    ed.set_title("New string key", "", True)
    ed.set_type_options(["string", "hash"])
    ed.set_field_visible(True)
    ed.set_ttl_visible(True)
    ed.set_check_visible(True)
    ed.resize(*T.MIN_EDIT_DIALOG)
    out["edit"] = ed
    ae = AddEntryDialogView()
    ae.set_presenter(P())
    ae.set_title("orders", "prod", "#D64545")
    ae.set_fields([["type", "order"], ["body", "x"]], 0)
    ae.resize(*T.MIN_EDIT_DIALOG)
    out["add_entry"] = ae
    pb = PublishDialogView()
    pb.set_presenter(P())
    pb.set_identity("stage", "stage", "#F5B544")
    pb.show_status("Delivered to 12 subscribers on this node.")
    pb.resize(*T.MIN_EDIT_DIALOG)
    out["publish"] = pb
    ud = UpdateDialogView()
    ud.set_presenter(P())
    ud.show_settings(True, "stable", True)
    ud.show_status("You have Kelid 0.0.1. Last checked: never.")
    ud.show_disclosure("When this is on, Kelid asks github.com for a small signed file at most once a day. " * 3)
    ud.resize(*T.MIN_UPDATE_DIALOG)
    out["updates"] = ud
    ub = UpdateBannerView()
    ub.set_presenter(P())
    ub.show_banner("Kelid 0.9.0 is available (you have 0.0.1).", True, True)
    ub.resize(T.MIN_WINDOW[0], 44)
    out["update_banner"] = ub
    for v in out.values():
        v.show()
    app.processEvents()
    return out


@pytest.fixture(scope="module")
def views(app):
    v = _views(app)
    yield v
    for w in v.values():
        w.close()


def _visible(root: QWidget, kinds):
    for w in root.findChildren(kinds):
        if w.isVisibleTo(root) and w.width() > 0:
            yield w


def _in_scroll_area(w: QWidget) -> bool:
    p = w.parent()
    while p is not None:
        if isinstance(p, QScrollArea):
            return True
        p = p.parent()
    return False


def _inside(w: QWidget, root: QWidget) -> bool:
    """Fully inside the window; widgets in a scroll area only need to fit sideways (they scroll vertically)."""
    top_left = w.mapTo(root, w.rect().topLeft())
    fits_x = top_left.x() >= 0 and top_left.x() + w.width() <= root.width()
    if _in_scroll_area(w):
        return fits_x
    return fits_x and top_left.y() >= 0 and top_left.y() + w.height() <= root.height()


def _label(w) -> str:
    return f"{type(w).__name__}#{w.objectName() or '-'} '{getattr(w, 'text', lambda: '')()[:20]}' {w.width()}x{w.height()}"


def test_windows_have_minimum_sizes(views):
    assert (views["main@min"].minimumWidth(), views["main@min"].minimumHeight()) == T.MIN_WINDOW
    d = views["server_dialog"]
    assert (d.minimumWidth(), d.minimumHeight()) == T.MIN_SERVER_DIALOG
    st = views["settings"]
    assert (st.minimumWidth(), st.minimumHeight()) == T.MIN_SETTINGS_DIALOG
    sc = views["shortcuts"]
    assert (sc.minimumWidth(), sc.minimumHeight()) == T.MIN_SHORTCUTS_DIALOG
    g = views["guide"]
    assert (g.minimumWidth(), g.minimumHeight()) == T.MIN_GUIDE_DIALOG
    assert views["command_log"].minimumWidth() >= T.MIN_LOG_W
    assert (views["confirm"].minimumWidth(), views["confirm"].minimumHeight()) == T.MIN_CONFIRM_DIALOG
    assert (views["prompt"].minimumWidth(), views["prompt"].minimumHeight()) == T.MIN_PROMPT_DIALOG
    assert (views["conflict"].minimumWidth(), views["conflict"].minimumHeight()) == T.MIN_CONFLICT_DIALOG
    assert (views["edit"].minimumWidth(), views["edit"].minimumHeight()) == T.MIN_EDIT_DIALOG


def test_buttons_inputs_combos_and_pills_follow_the_contract(views):
    bad = []
    for name, root in views.items():
        for w in _visible(root, QWidget):
            if isinstance(w.parent(), (QLineEdit, QComboBox)):     # internal clear / drop-down children
                continue
            oid = w.objectName()
            if isinstance(w, QToolButton):
                bad.append(f"{name}: unexpected QToolButton {_label(w)}")
                continue
            if isinstance(w, QPushButton):
                want = BUTTONS.get(oid)
                if want is None:
                    bad.append(f"{name}: button style '{oid}' is not in the contract")
                    continue
            elif isinstance(w, QSpinBox):
                continue
            elif isinstance(w, QLineEdit):
                want = INPUTS.get(oid)
            elif isinstance(w, QComboBox):
                want = COMBOS.get(oid)
                if type(w.itemDelegate()) is not QStyledItemDelegate:
                    bad.append(f"{name}: combo popup needs style_combo(): {_label(w)}")
            elif isinstance(w, QLabel) and oid in PILLS:
                want = (T.W_BADGE, PILLS[oid])
                if w.width() < w.sizeHint().width():
                    bad.append(f"{name}: pill text is clipped: {_label(w)}")
            else:
                continue
            if want is None:
                bad.append(f"{name}: '{oid}' is not in the contract")
                continue
            min_w, h = want
            if w.height() != h:
                bad.append(f"{name}: height {w.height()} != {h}: {_label(w)}")
            if w.width() < min_w:
                bad.append(f"{name}: width {w.width()} < {min_w}: {_label(w)}")
            if w.width() < w.minimumSizeHint().width():
                bad.append(f"{name}: squeezed below its minimum hint: {_label(w)}")
    assert not bad, "\n".join(bad)


def test_nothing_is_clipped_at_the_minimum_size(views):
    bad = []
    for name, root in views.items():
        for w in _visible(root, QWidget):
            if isinstance(w.parent(), (QLineEdit, QComboBox)) or not isinstance(
                    w, (QPushButton, QLineEdit, QComboBox, QCheckBox)):
                continue
            if not _inside(w, root):
                bad.append(f"{name}: {_label(w)} is outside its window")
    assert not bad, "\n".join(bad)


def test_splitters_are_grabbable_and_panes_fit(views):
    bad = []
    for name, root in views.items():
        for sp in root.findChildren(QSplitter):
            if sp.handleWidth() != T.HANDLE_W:
                bad.append(f"{name}: handle {sp.handleWidth()} != {T.HANDLE_W}")
            if sp.childrenCollapsible():
                bad.append(f"{name}: splitter children are collapsible")
    main = views["main@min"]
    horiz = [s for s in main.findChildren(QSplitter) if s.orientation().name == "Horizontal"]
    for sp in horiz:
        total = sum(sp.widget(i).minimumSizeHint().width() for i in range(sp.count())) + sp.handleWidth() * (sp.count() - 1)
        if total > main.width():
            bad.append(f"main@min: pane minimums {total} exceed the window width {main.width()}")
    assert not bad, "\n".join(bad)


def test_tables_have_token_row_and_header_heights(views):
    bad = []
    for name, root in views.items():
        for t in root.findChildren(QTableView):
            if t.objectName() == "pagedTable" or t.horizontalHeader().isVisibleTo(t):
                if t.verticalHeader().defaultSectionSize() < T.ROW:
                    bad.append(f"{name}: row {t.verticalHeader().defaultSectionSize()} < {T.ROW}")
                if t.horizontalHeader().isVisibleTo(t) and t.horizontalHeader().height() < T.HEADER_H:
                    bad.append(f"{name}: header {t.horizontalHeader().height()} < {T.HEADER_H}")
    keys = views["main@min"].findChildren(QTableView)
    assert any(t.verticalHeader().defaultSectionSize() >= T.ROW for t in keys)
    assert not bad, "\n".join(bad)


def test_stylesheet_radii_stay_on_the_scale():
    allowed = {T.R_CONTROL, T.R_CONTAINER, T.H_CHIP // 2, T.H_BADGE // 2, T.SCROLL_W // 2, 3, 5, 6}
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", T.QSS)
    seen_control = False
    for selector, body in rules:
        m = re.search(r"border-radius:\s*(\d+)px", body)
        if not m:
            continue
        r = int(m.group(1))
        assert r in allowed, f"radius {r}px on '{selector.strip()}' is not a design token"
        if re.search(r"QPushButton\s*$|QLineEdit,|QComboBox,", selector.strip()) and "::" not in selector:
            assert r == T.R_CONTROL, f"controls use {T.R_CONTROL}px, got {r}px on '{selector.strip()}'"
            seen_control = True
    assert seen_control


def test_server_dialog_shows_the_test_result_outside_the_scroll_area(app):
    # "Test connection" printed its result at the bottom of the scrolling form, below the fold, so it looked like nothing happened
    d = ServerDialogView()
    d.set_presenter(P())
    d.resize(*theme.MIN_SERVER_DIALOG)
    d.show()
    app.processEvents()
    assert not d.status.isVisible()                       # empty until there is something to say
    d.show_status("Connection refused: Nothing is listening on that host and port.", "error")
    app.processEvents()
    assert d.status.isVisible()
    assert not _in_scroll_area(d.status)
    bottom = d.status.mapTo(d, d.status.rect().bottomLeft()).y()
    assert bottom <= d.test_btn.mapTo(d, d.test_btn.rect().topLeft()).y()   # just above the buttons, inside the dialog
    d.show_status("", "info")
    assert not d.status.isVisible()
    d.close()
