"""End to end: real views + presenters + Session against the throwaway server (loopback only, db 15).

Keys are written and deleted only under this module's own prefix, by a separate plain client.
"""
from __future__ import annotations

import os
import socket
import time
import uuid

import pytest

redis = pytest.importorskip("redis")

from PySide6.QtWidgets import QApplication

from kelid.domain.profile import ConnectionProfile
from kelid.services.session import Session
from kelid.ui.browser_presenter import BrowserPresenter
from kelid.ui.browser_view import BrowserView
from kelid.ui.command_log_presenter import CommandLogPresenter
from kelid.ui.qt_async import QtScheduler, QtWatch
from kelid.ui.value_panel_presenter import ValuePanelPresenter

ADDR = os.environ.get("KELID_TEST_REDIS", "127.0.0.1:6391")
HOST, _, _PORT = ADDR.rpartition(":")
PORT = int(_PORT or 0)
DB = 15


def _reachable() -> bool:
    if HOST not in ("127.0.0.1", "localhost", "::1") or PORT in (0, 6379):
        return False
    try:
        with socket.create_connection((HOST, PORT), timeout=1.0) as s:
            s.sendall(b"PING\r\n")
            return s.recv(16).startswith(b"+PONG")
    except OSError:
        return False


if not _reachable():
    pytest.skip(f"throwaway server at {ADDR} not reachable", allow_module_level=True)


def pump(cond, timeout=15.0, what="condition"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


class Events:
    def on_state(self, *a): pass
    def on_databases(self, *a): pass


@pytest.fixture
def env():
    app = QApplication.instance() or QApplication([])
    pfx = f"kelid:live:{uuid.uuid4().hex[:8]}:"
    raw = redis.Redis(host=HOST, port=PORT, db=DB, socket_timeout=5)
    raw.set(pfx + "a:1", "one"); raw.set(pfx + "a:2", "two"); raw.hset(pfx + "h", "f", "v")
    profile = ConnectionProfile(name="live", host=HOST, port=PORT, db=DB)
    sched, watch = QtScheduler(), QtWatch()
    session = Session(profile, lambda: None, scheduler=sched)
    view = BrowserView(); view.resize(900, 600); view.show()
    vp = ValuePanelPresenter(view.value_panel, session, watch); view.value_panel.set_presenter(vp)
    lp = CommandLogPresenter(view.log_view, session.log, sched, "live"); view.log_view.set_presenter(lp)
    bp = BrowserPresenter(view, session, watch, profile, Events(), vp, lp, sched)
    view.set_presenter(bp)
    bp.on_opened()
    bp.pfx = pfx
    pump(lambda: view.scan_btn.isEnabled() and view.scan_btn.text() == "Refresh", what="first scan")
    yield bp, view, vp, raw, pfx
    bp.on_closed()
    for k in raw.scan_iter(match=pfx + "*"):
        raw.delete(k)
    raw.close()


def _pattern(bp, view, pfx):
    view.pattern.setText(pfx + "*")
    bp.on_scan_clicked(view.pattern.text())
    pump(lambda: view.scan_btn.isEnabled() and "Last scanned" in view.scan_caption.text(), what="pattern scan")


def test_refresh_picks_up_added_and_removed_keys_and_keeps_the_selection(env):
    bp, view, vp, raw, pfx = env
    _pattern(bp, view, pfx)
    assert view.keys.total_keys() == 3 and view.scan_btn.text() == "Refresh"
    view.keys.select_key((pfx + "a:1").encode())
    bp.on_key_selected((pfx + "a:1").encode(), "string", -1)
    pump(lambda: view.value_panel.fresh.text().startswith("Read "), what="value read")
    raw.set(pfx + "b:9", "new"); raw.delete(pfx + "a:2")          # someone else changes the database
    assert view.keys.total_keys() == 3                            # not refreshed by itself
    view.scan_btn.click()                                          # the one Scan/Refresh button
    pump(lambda: view.notice.text().startswith("Refreshed"), what="refresh notice")
    assert view.notice.text() == "Refreshed: 1 added, 1 removed"
    assert view.keys.total_keys() == 3
    assert view.keys.select_key((pfx + "b:9").encode()) == ("string", -1)
    assert view.keys.select_key((pfx + "a:2").encode()) is None
    assert "Last scanned" in view.scan_caption.text() and view.scan_caption.text().endswith("· 3 keys")
    assert view.value_panel.fresh.text().startswith("Read ")      # the open value was not blanked


def test_reload_shows_a_changed_value(env):
    bp, view, vp, raw, pfx = env
    _pattern(bp, view, pfx)
    key = (pfx + "a:1").encode()
    view.keys.select_key(key); bp.on_key_selected(key, "string", -1)
    pump(lambda: view.value_panel.fresh.text().startswith("Read "))
    assert "one" in view.value_panel.text.toPlainText()
    raw.set(pfx + "a:1", "changed!")
    view.value_panel.reload_btn.click()
    pump(lambda: view.value_panel.fresh.text().endswith("· changed"), what="reload")
    assert "changed!" in view.value_panel.text.toPlainText()
    view.value_panel.reload_btn.click()
    pump(lambda: view.value_panel.fresh.text().endswith("· unchanged"), what="second reload")


def test_reload_of_a_key_deleted_meanwhile_says_so_and_refresh_removes_it(env):
    bp, view, vp, raw, pfx = env
    _pattern(bp, view, pfx)
    key = (pfx + "a:2").encode()
    view.keys.select_key(key); bp.on_key_selected(key, "string", -1)
    pump(lambda: view.value_panel.fresh.text().startswith("Read "))
    raw.delete(key)
    view.value_panel.reload_btn.click()
    pump(lambda: view.value_panel.msg_title.text() == "This key no longer exists", what="gone message")
    view.scan_btn.click()
    pump(lambda: view.notice.text().startswith("Refreshed"))
    assert view.keys.select_key(key) is None
    assert view.selected_label.text().endswith("not in the list")


def test_a_refresh_never_sends_a_write(env):
    bp, view, vp, raw, pfx = env
    _pattern(bp, view, pfx)
    view.scan_btn.click()
    pump(lambda: view.notice.text().startswith("Refreshed"))
    names = [e.command.upper() for e in bp._session.log.snapshot()]
    assert "SCAN" in names                                        # the log has entries: the check below is not vacuous
    assert not {"SET", "DEL", "EXPIRE", "FLUSHDB", "FLUSHALL", "HSET", "UNLINK", "RENAME"} & set(names)
