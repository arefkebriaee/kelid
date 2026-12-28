"""Stream viewer: the presenter with fakes, then the real value panel against the throwaway Redis (6391)."""
import os
import socket
import uuid
from concurrent.futures import Future

import pytest
import redis

from kelid.domain import streams as st
from kelid.domain.profile import ConnectionProfile
from kelid.services.session import Session
from kelid.ui.stream_presenter import StreamPresenter, duration, preview


class View:
    def __init__(self): self.calls = []
    def __getattr__(self, name): return lambda *a: self.calls.append((name, a))
    def last(self, name): return next(a for n, a in reversed(self.calls) if n == name)


class Fake:
    """Every stream_* call returns a future the test resolves."""
    def __init__(self, version="7.2.0"):
        self.pending, self.asked = [], []
        self.info = type("I", (), {"product": "Redis", "version": version})()

    def __getattr__(self, name):
        def call(*args):
            f = Future()
            self.asked.append((name, args))
            self.pending.append(f)
            return f
        return call


def make(version="7.2.0"):
    view, session = View(), Fake(version)
    watch = lambda f, cb: f.add_done_callback(lambda d: cb(d.exception() or d.result()))
    return StreamPresenter(view, session, watch), view, session


def entry(n, *fields):
    return st.Entry(st.StreamId(n, 0), fields or ((b"n", str(n).encode()),))


def test_late_replies_are_dropped_after_another_key_is_opened():
    p, v, s = make()
    p.open(b"one")
    p.open(b"two")
    s.pending[0].set_result(st.EntryPage((entry(1),)))
    assert not any(n == "show_entries" for n, _ in v.calls)
    s.pending[1].set_result(st.EntryPage((entry(2),), has_older=True))
    assert v.last("show_entries")[1] == ["2-0"] and v.last("set_entries_footer")[1:] == (False, False, True)


def test_older_newer_and_newest_ask_from_the_right_edge():
    p, v, s = make()
    p.open(b"k")
    s.pending[-1].set_result(st.EntryPage((entry(20), entry(11)), has_older=True))
    p.on_older()
    assert s.asked[-1] == ("stream_entries", (b"k", "", "", st.StreamId(11, 0), None))
    s.pending[-1].set_result(st.EntryPage((entry(10), entry(1)), has_newer=True))
    p.on_newer()
    assert s.asked[-1] == ("stream_entries", (b"k", "", "", None, st.StreamId(10, 0)))
    p.on_newest()
    assert s.asked[-1] == ("stream_entries", (b"k", "", "", None, None))


def test_filter_covers_the_loaded_page_and_selection_follows():
    p, v, s = make()
    p.open(b"k")
    s.pending[-1].set_result(st.EntryPage((entry(2, (b"user", b"sara")), entry(1, (b"user", b"ali")))))
    p.on_filter_changed("ali")
    assert v.last("show_entries")[1] == ["1-0"] and v.last("show_fields")[1] == [["user", "ali"]]
    assert "1 matches in 2 loaded" in v.last("set_entries_footer")[0]
    p.on_entry_selected(0)
    assert v.last("show_value")[1:] == ("ali", "text")


def test_bad_range_is_refused_without_a_read():
    p, v, s = make()
    p.open(b"k")
    reads = len(s.asked)
    p.on_apply_range("soon", "")
    assert len(s.asked) == reads and "UTC date" in v.last("set_notice")[0]


def test_field_modes_and_binary_default():
    p, v, s = make()
    p.open(b"k")
    s.pending[-1].set_result(st.EntryPage((entry(1, (b"bin", b"\x00\x01"), (b"j", b'{"a":1}')),)))
    assert v.last("show_value")[2] == "hex"
    p.on_field_selected("entries", 1)
    assert v.last("show_value")[2] == "text"
    p.on_mode_changed("entries", "json")
    assert '"a": 1' in v.last("show_value")[1]


def test_group_drill_down_pending_pages_and_back():
    p, v, s = make()
    p.open(b"k")
    p.on_tab("groups")
    s.pending[-1].set_result([st.Group(b"g", 1, 2, st.StreamId(2, 0), None)])
    assert v.last("show_groups")[0][0] == ["g", "1", "2", "2-0", "unknown"]
    p.on_group_activated(0)
    s.pending[-1].set_result([st.Consumer(b"alice", 2, 1500, None)])
    assert v.last("show_consumers")[0] == [["alice", "2", "1 s", "—"]]
    p.on_consumer_activated(0)
    assert [n for n, _ in s.asked[-2:]] == ["stream_pending_summary", "stream_pending"]
    assert s.asked[-1][1] == (b"k", b"g", None, b"alice", 0)
    s.pending[-2].set_result(st.PendingSummary(700, st.StreamId(1, 0), st.StreamId(9, 0), ((b"alice", 700),)))
    assert v.last("set_pending_filters")[1:3] == (["All consumers", "alice"], 1)
    row = st.PendingRow(st.StreamId(1, 0), b"alice", 5000, 1)
    s.pending[-1].set_result(st.PendingPage((row,), st.StreamId(2, 0)))
    assert v.last("show_pending")[2:] == (False, True)
    p.on_pending_next()
    assert s.asked[-1][1] == (b"k", b"g", st.StreamId(2, 0), b"alice", 0)
    s.pending[-1].set_result(st.PendingPage((row,), None))
    assert v.last("show_pending")[2:] == (True, False)
    p.on_pending_selected(0)
    s.pending[-1].set_result(None)
    assert "still pending" in v.last("show_fields")[2]
    p.on_pending_apply(1, "x")
    assert "whole number" in v.last("set_notice")[0]
    p.on_pending_apply(0, "30")
    assert s.asked[-1][1] == (b"k", b"g", None, None, 30_000)
    p.on_back()
    assert v.last("show_group") == ("",) and s.asked[-1][0] == "stream_groups"


def test_idle_filter_needs_redis_6_2():
    p, v, s = make("6.0.16")
    p.open(b"k")
    p.on_tab("groups")
    s.pending[-1].set_result([st.Group(b"g", 0, 0, None, None)])
    p.on_group_activated(0)
    p.on_group_tab("pending")
    s.pending[-2].set_result(st.PendingSummary(0, None, None))
    assert v.last("set_pending_filters")[4] is False and s.asked[-1][1][4] == 0


def test_errors_are_shown_and_disconnected_reads_nothing():
    p, v, s = make()
    p.open(b"k")
    s.pending[-1].set_exception(RuntimeError("NOPERM no XREVRANGE for you"))
    assert v.last("set_notice")[0].startswith("Not allowed")
    p.set_available(False)
    reads = len(s.asked)
    p.on_newest()
    assert len(s.asked) == reads and "Not connected" in v.last("set_notice")[0]


def test_helpers():
    assert [duration(x) for x in (None, 5, 1500, 600_000, 7_200_000, 259_200_000)] == \
        ["—", "5 ms", "1 s", "10 min", "2 h", "3 d"]
    many = entry(1, *((b"f%d" % i, b"v") for i in range(9)))
    assert "+3 more" in preview(many)


# ---- the real widgets against a real server ----------------------------------------------------
ADDR = os.environ.get("KELID_TEST_REDIS", "127.0.0.1:6391")
HOST, _, _PORT = ADDR.rpartition(":")
PORT = int(_PORT or 0)


def _reachable() -> bool:
    if HOST not in ("127.0.0.1", "localhost", "::1") or PORT in (0, 6379):
        return False
    try:
        with socket.create_connection((HOST, PORT), timeout=1.0):
            return True
    except OSError:
        return False


@pytest.mark.skipif(not _reachable(), reason="throwaway Redis not reachable")
def test_value_panel_browses_a_stream_end_to_end(tmp_path):
    from PySide6.QtWidgets import QApplication

    from kelid.ui import theme
    from kelid.ui.value_panel_presenter import ValuePanelPresenter
    from kelid.ui.value_panel_view import ValuePanelView

    app = QApplication.instance() or QApplication([])
    previous_style = app.styleSheet()
    app.setStyleSheet(theme.QSS)
    raw = redis.Redis(host=HOST, port=PORT, db=15, protocol=2)
    key = f"kelid:stmui:{uuid.uuid4().hex}".encode()
    for i in range(1, 251):
        raw.xadd(key, {b"user": "سارا".encode(), b"n": str(i).encode()}, id=f"{1700000000000 + i}-0")
    raw.xgroup_create(key, "billing", id="0")
    raw.xreadgroup("billing", "alice", {key: ">"}, count=30)
    session = Session(ConnectionProfile(name="ui", host=HOST, port=PORT, db=15), lambda: None)
    try:
        session.connect().result(10)

        def watch(future, done):
            error = future.exception(10)
            done(error if error else future.result())

        view = ValuePanelView()
        panel = ValuePanelPresenter(view, session, watch)
        view.set_presenter(panel)
        view.resize(760, 640)
        view.show()
        panel.open(key)
        stream = view.stream_view
        assert view.stack.currentWidget() is stream and not view.toolbar.isVisible()
        assert stream.entries.rowCount() == 100 and stream.older.isEnabled() and not stream.newer.isEnabled()
        assert stream.detail.fields.rowCount() == 2
        app.processEvents()
        view.grab().save(str(tmp_path / "entries.png"))
        stream.older.click()
        assert stream.entries.item(0, 0).text() == "1700000000150-0" and stream.newer.isEnabled()
        panel.reload()
        assert stream.entries.item(0, 0).text() == "1700000000150-0"        # reload keeps the page
        stream.tab_buttons["summary"].click()
        assert stream.summary.item(0, 1).text() == "250"
        stream.tab_buttons["groups"].click()
        stream.presenter.on_group_activated(0)
        assert stream.consumers.item(0, 0).text() == "alice"
        stream.group_tabs["pending"].click()
        assert stream.pending.rowCount() == 30
        stream.pending.setCurrentCell(2, 0)
        assert stream.pending_detail.fields.rowCount() == 2
        app.processEvents()
        view.grab().save(str(tmp_path / "pending.png"))
        view.resize(theme.MIN_VALUE_W, theme.MIN_VALUE_H)
        stream.tab_buttons["entries"].click()
        app.processEvents()
        view.grab().save(str(tmp_path / "small.png"))
        assert view.width() == theme.MIN_VALUE_W and not stream.detail.isVisible()
        assert stream.entries.viewport().height() >= theme.ROW * 3 // 2              # rows stay readable
        assert raw.xpending(key, "billing")["pending"] == 30                # looking changed nothing
        panel.open(key + b":none")
        assert view.stack.currentWidget() is not stream
    finally:
        session.close()
        raw.delete(key)
        app.setStyleSheet(previous_style)
