"""Refresh of the key list (FR-KEY-022), value reload and the freshness labels."""
from concurrent.futures import Future

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from kelid.domain.format import age_text
from kelid.domain.paging import Page
from kelid.services.reconnect import ConnState, ConnStatus
from kelid.services.session import ScanPage, ValueHead
from kelid.ui.keytree.widget import KeyTreeWidget
from kelid.ui.value_panel_presenter import ValuePanelPresenter

from test_reconnect_presenter import Sched, mk
from test_value_panel import Panel, Sess as VSess, immediate, mk as vmk


# ---- freshness text -----------------------------------------------------------------------------
def test_age_text_clock_then_minutes_then_hours_and_stale_threshold():
    t, now = 1_000_000.0, 1_000_000.0
    assert age_text("Last scanned", "Scanned", t, now + 10, 600) == (
        "Last scanned " + __import__("time").strftime("%H:%M:%S", __import__("time").localtime(t)), False)
    assert age_text("Last scanned", "Scanned", t, now + 12 * 60, 600) == ("Scanned 12 min ago", True)
    assert age_text("Read", "Read", t, now + 6 * 60, 300) == ("Read 6 min ago", True)
    assert age_text("Read", "Read", t, now + 4 * 60, 300)[1] is False
    assert age_text("Read", "Read", t, now + 3 * 3600, 300) == ("Read 3 h ago", True)


# ---- refresh: presenter -----------------------------------------------------------------------------
def test_refresh_keeps_the_old_list_until_commit_and_never_resets():
    p, v, s, sc = mk()
    base = len(v.calls)
    p.on_refresh_clicked("")
    names = v.names()[base:]
    assert "begin_staging" in names and "reset_keys" not in names and "add_keys" not in names
    assert s.scans[-1] == (0, None) and v.ctrl == (False, True)
    s.resolve(ScanPage(0, [b"a", b"b"], ["string"] * 2, [-1, -1]))
    assert v.last("stage_keys")[0] == [b"a", b"b"]
    names = v.names()[base:]
    assert "commit_staging" in names and "reset_keys" not in names
    assert v.last("set_scan_button") == ("Refresh", "Refresh the key list (F5)")
    assert v.ctrl == (True, False)


def test_refresh_announces_the_difference():
    p, v, s, sc = mk()
    v.commit_staging = lambda sort, types: (True, (3, 2))
    p.on_refresh_clicked("")
    s.resolve(ScanPage(0, [b"a"], ["string"], [-1]))
    assert v.last("show_notice") == ("Refreshed: 3 added, 2 removed",)
    v.commit_staging = lambda sort, types: (True, (0, 0))
    p.on_refresh_clicked(""); s.pending.clear()
    s.resolve if False else None


def test_double_refresh_and_refresh_during_a_scan_are_ignored():
    p, v, s, sc = mk()
    p.on_refresh_clicked("")
    n = len(s.scans)
    p.on_refresh_clicked(""); p.on_refresh_key("")
    assert len(s.scans) == n                                   # coalesced: one scan
    p2, v2, s2, sc2 = mk()
    p2.on_scan_clicked("")                                     # a hard scan is running
    n2 = len(s2.scans)
    p2.on_refresh_clicked("")
    assert len(s2.scans) == n2


def test_refresh_is_ignored_when_not_connected_and_f5_retries_while_the_banner_is_up():
    p, v, s, sc = mk()
    s.emit(ConnStatus(ConnState.RECONNECTING, 1, 8.0)); sc.run_all()
    n = len(s.scans)
    p.on_refresh_clicked("")
    assert len(s.scans) == n and s.calls2 == []
    p.on_refresh_key("")                                       # F5 / Ctrl+R while the banner shows
    assert s.calls2 == ["retry_now"]


def test_stop_during_refresh_keeps_the_old_list():
    p, v, s, sc = mk()
    p.on_refresh_clicked("")
    p.on_stop_clicked()
    assert "discard_staging" in v.names() and "commit_staging" not in v.names()
    assert v.ctrl == (True, False) and "cancelled" in v.prog[3]
    s.resolve(ScanPage(0, [b"z"], ["string"], [-1]))           # a late page is dropped (generation)
    assert "stage_keys" not in v.names() or v.last("stage_keys")[0] != [b"z"]


def test_refresh_error_keeps_the_old_list_and_says_so():
    p, v, s, sc = mk()
    p.on_refresh_clicked("")
    s.resolve(RuntimeError("boom"))
    assert "discard_staging" in v.names() and "commit_staging" not in v.names()
    assert "Showing the previous list" in v.last("show_scan_error")[0] and v.ctrl == (True, False)


def test_edited_pattern_makes_the_button_a_hard_scan():
    p, v, s, sc = mk()
    p.on_scan_button("user:*")
    assert s.scans[-1] == (0, "user:*") and "reset_keys" in v.names()[-6:] or v.keys == []
    assert "begin_staging" not in v.names()


def test_reconnect_refreshes_instead_of_blanking_the_list():
    p, v, s, sc = mk()
    s.emit(ConnStatus(ConnState.RECONNECTING, 1, 1.0)); sc.run_all()
    base = len(v.calls)
    s.emit(ConnStatus(ConnState.CONNECTED, 0, None, "", 2)); sc.run_all()
    assert "begin_staging" in v.names()[base:] and "reset_keys" not in v.names()[base:]


def test_db_switch_discards_a_running_refresh_and_is_a_hard_reset():
    p, v, s, sc = mk()
    p.on_refresh_clicked("")
    p.on_db_changed(3)
    assert "discard_staging" in v.names() and v.last("set_scan_button")[0] == "Scan"


def test_selected_key_missing_after_refresh_keeps_value_and_says_not_in_list():
    p, v, s, sc = mk()
    p.on_key_selected(b"a", "string", -1)
    s.pending.pop(0).set_exception(ConnectionError("x"))      # the value read ends; the key stays selected
    p.on_refresh_clicked("")
    s.resolve(ScanPage(0, [b"z"], ["string"], [-1]))
    assert v.last("show_selected")[0].endswith("not in the list")
    assert "clear" not in [n for n in v.panel.names()[-3:]]    # the value panel was not blanked


def test_caption_shows_time_count_and_goes_amber_when_old():
    now = [1_000_000.0]
    from kelid.domain.profile import ConnectionProfile
    from kelid.ui.browser_presenter import BrowserPresenter
    from test_reconnect_presenter import FakeBrowser, FakeEvents, FakePanel, Sess, INFO
    v, s, sc = FakeBrowser(), Sess(), Sched()
    panel = FakePanel(); vp = ValuePanelPresenter(panel, s, immediate)
    p = BrowserPresenter(v, s, immediate, ConnectionProfile(name="t"), FakeEvents(), vp, None, sc, clock=lambda: now[0])
    p.on_opened(); s.resolve(INFO); s.resolve(ScanPage(0, [b"a", b"b"], ["string"] * 2, [-1, -1])); s.resolve({0: 2})
    text, stale, tip = v.last("set_scan_caption")
    assert text.startswith("Last scanned ") and text.endswith("· 2 keys") and not stale and tip
    now[0] += 11 * 60
    sc.run_all()                                               # the 30 s tick
    text, stale, _ = v.last("set_scan_caption")
    assert text.startswith("Scanned 11 min ago") and stale


# ---- refresh: the tree widget -------------------------------------------------------------------------
@pytest.fixture
def tree():
    QApplication.instance() or QApplication([])
    w = KeyTreeWidget(); w.resize(400, 300); w.show()
    return w


def _load(w, keys):
    w.add_keys(keys, ["string"] * len(keys), [-1] * len(keys)); w.finish("alpha", [])
    w.doItemsLayout()                                          # the offscreen widget needs a layout pass for a scroll range


def test_commit_staging_keeps_expanded_folders_and_reports_the_diff(tree):
    old = [f"a:{i}".encode() for i in range(5)] + [f"b:{i}".encode() for i in range(5)]
    _load(tree, old)
    tree.select_key(b"b:2")                                    # opens folder b
    tree.begin_staging()
    new = old[:4] + [f"b:{i}".encode() for i in range(5)] + [b"c:1"]          # a:4 gone, c:1 new
    tree.stage_keys(new, ["string"] * len(new), [-1] * len(new))
    ordered, diff = tree.commit_staging("alpha", [])
    assert ordered and diff == (1, 1)
    assert tree.select_key(b"b:2") == ("string", -1)
    m = tree.model()
    assert any(m.data(m.index(r, 0), Qt.ItemDataRole.DisplayRole) == "2" for r in range(m.rowCount()))
    assert tree.total_keys() == len(new)


def test_commit_without_staging_and_discard_are_safe(tree):
    _load(tree, [b"x"])
    tree.begin_staging(); tree.discard_staging()
    assert tree.total_keys() == 1
    ordered, diff = tree.commit_staging("alpha", [])
    assert diff is None


def test_scroll_position_survives_a_refresh(tree):
    keys = [f"k{i:05d}".encode() for i in range(400)]
    _load(tree, keys)
    tree.verticalScrollBar().setValue(2000)
    before = tree.verticalScrollBar().value()
    assert before > 1000
    tree.begin_staging(); tree.stage_keys(keys + [b"zz"], ["string"] * 401, [-1] * 401)
    tree.commit_staging("alpha", [])
    assert abs(tree.verticalScrollBar().value() - before) <= 2


def test_scroll_position_when_the_anchor_key_is_deleted(tree):
    keys = [f"k{i:05d}".encode() for i in range(400)]
    _load(tree, keys)
    tree.verticalScrollBar().setValue(2000)
    anchor = tree.rowAt(0)
    tree.begin_staging(); rest = [k for i, k in enumerate(keys) if i != anchor]
    tree.stage_keys(rest, ["string"] * len(rest), [-1] * len(rest))
    tree.commit_staging("alpha", [])
    assert tree.verticalScrollBar().value() > 0                # clamped to the old position, not reset to the top


def test_clicking_the_selected_key_again_emits_reclicked(tree):
    from PySide6.QtTest import QTest
    _load(tree, [b"a", b"b"])
    heard = []
    tree.key_reclicked.connect(heard.append)
    pos = tree.visualRect(tree.model().index(0, 0)).center()
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert heard == []                                         # the first click selects
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert heard == [b"a"]


# ---- value reload -----------------------------------------------------------------------------------------
def _open_string(p, s, data=b"hello", size=None):
    p.open(b"k"); s.ok(ValueHead(b"k", "string", -1, size or len(data))); s.ok(data)


def test_reload_keeps_mode_and_old_body_and_reports_unchanged_then_changed():
    p, v, s = vmk()
    _open_string(p, s, b'{"a":1}')
    p.on_mode_changed("json")
    base = len(v.calls)
    p.reload()
    assert "show_loading" not in v.names()[base:] and v.last("set_freshness")[0] == "Reading…"
    s.ok(ValueHead(b"k", "string", -1, 7)); s.ok(b'{"a":1}')
    assert v.last("set_controls")[1] == "json" and v.last("set_freshness")[0].endswith("· unchanged")
    p.reload(); s.ok(ValueHead(b"k", "string", -1, 7)); s.ok(b'{"a":2}')
    assert v.last("set_freshness")[0].endswith("· changed")


def test_reload_is_ignored_while_reading_or_unavailable_and_load_more_does_not_touch_read_time():
    p, v, s = vmk()
    p.open(b"k")
    n = len(s.log); p.reload(); assert len(s.log) == n         # still reading
    s.ok(ValueHead(b"k", "string", -1, 3)); s.ok(b"abc")
    p.set_available(False); p.reload(); assert len(s.log) == n + 1      # nothing new was read
    assert v.last("set_reload_enabled") == (False,)
    p.set_available(True); assert v.last("set_reload_enabled") == (True,)


def test_reload_of_a_deleted_key_shows_it_is_gone():
    p, v, s = vmk()
    _open_string(p, s)
    p.reload(); s.ok(ValueHead(b"k", "none", -1, 0))
    assert v.last("show_message")[0] == "This key no longer exists" and "F5" in v.last("show_message")[1]
    assert v.last("set_reload_enabled") == (True,)             # reload stays available as a retry


def test_reload_failure_keeps_the_old_value_with_a_note():
    p, v, s = vmk()
    _open_string(p, s, b"first")
    p.reload(); s.fail(ConnectionError("link down"))
    assert "Reload failed" in v.last("set_banner")[0] and "Showing the data read at" in v.last("set_banner")[0]
    p.on_mode_changed("hex")                                   # the old value is still live
    assert v.last("show_text")[0].startswith("00000000:")


def test_reload_of_a_collection_returns_to_page_one_and_keeps_the_filter():
    p, v, s = vmk()
    rows = [[f"f{i}".encode(), b"v"] for i in range(3)]
    p.open(b"k"); s.ok(ValueHead(b"k", "hash", -1, 3)); s.ok(Page(rows, None, 3))
    p.on_filter_changed("f1")
    p.reload(); s.ok(ValueHead(b"k", "hash", -1, 3)); s.ok(Page(rows, None, 3))
    assert v.last("set_freshness")[0].endswith("· unchanged")
    assert v.last("show_table")[1] == [["f1", "v"]]            # the filter text survived


def test_reload_with_a_new_type_resets_the_filter():
    p, v, s = vmk()
    rows = [[f"f{i}".encode(), b"v"] for i in range(3)]
    p.open(b"k"); s.ok(ValueHead(b"k", "hash", -1, 3)); s.ok(Page(rows, None, 3)); p.on_filter_changed("f1")
    p.reload(); s.ok(ValueHead(b"k", "string", -1, 2)); s.ok(b"hi")
    assert v.last("set_filter_text") == ("",) and v.last("show_text")[0] == "hi"


def test_value_freshness_turns_stale_after_five_minutes():
    now = [5_000_000.0]
    s, v = VSess(), Panel(); p = ValuePanelPresenter(v, s, immediate, clock=lambda: now[0])
    _open_string(p, s)
    assert v.last("set_freshness")[1] is False
    now[0] += 6 * 60; p.refresh_age()
    text, stale, tip = v.last("set_freshness")
    assert text == "Read 6 min ago" and stale and tip
