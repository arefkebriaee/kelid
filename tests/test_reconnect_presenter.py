from kelid.domain.profile import ConnectionProfile
from kelid.services.reconnect import ConnectionLost, ConnState, ConnStatus
from kelid.services.session import ScanPage
from kelid.ui.browser_presenter import BrowserPresenter
from kelid.ui.value_panel_presenter import ValuePanelPresenter

from test_session_browser import INFO, FakeBrowser, FakeEvents, FakePanel, ManualSession, immediate


class Sess(ManualSession):
    def __init__(self):
        super().__init__(); self.subs = []; self.info = INFO; self.calls2 = []
    def subscribe_state(self, cb): self.subs.append(cb)
    def retry_now(self): self.calls2.append("retry_now")
    def stop_reconnect(self): self.calls2.append("stop")
    def open_value(self, key): self.opens = getattr(self, "opens", []) + [key]; return self._f()
    def emit(self, st):
        for cb in self.subs: cb(st)


class Sched:
    def __init__(self): self.jobs = []
    def post_delayed(self, ms, fn): self.jobs.append((ms, fn))
    def run_all(self):
        jobs, self.jobs = self.jobs, []
        for _, fn in jobs: fn()


def mk():
    v, s, sc = FakeBrowser(), Sess(), Sched()
    panel = FakePanel()
    vp = ValuePanelPresenter(panel, s, immediate)
    p = BrowserPresenter(v, s, immediate, ConnectionProfile(name="t"), FakeEvents(), vp, None, sc)
    p.on_opened(); p.ev = p._events; v.panel = panel
    s.resolve(INFO); s.resolve(ScanPage(0, [b"a"], ["string"], [-1])); s.resolve({0: 1})
    return p, v, s, sc


def banner(v): return [a for n, a in v.calls if n == "set_reconnect_banner"][-1]


def test_loss_shows_banner_countdown_and_disables_controls():
    p, v, s, sc = mk()
    s.emit(ConnStatus(ConnState.RECONNECTING, 1, 8.0, "Connection closed"))
    sc.run_all()                                          # the hop to the UI thread, then the tick
    text, kind, retry, stop = banner(v)
    assert "Reconnecting in 8s (attempt 1)" in text and kind == "warn" and retry and stop
    assert v.last("set_stale")[0] is True and v.last("set_stale")[1].startswith("Stale · ") and v.ctrl == (False, False)
    assert ("reconnecting", "Reconnecting · DB 0") in [(c[1], c[2]) for c in p.ev.calls if c[0] == "state"]
    assert ("set_connection_state", ("reconnecting", "Reconnecting…")) in v.calls


def test_failed_banner_has_server_text_and_retry():
    p, v, s, sc = mk()
    s.emit(ConnStatus(ConnState.RECONNECTING, 1, 1.0)); sc.run_all()
    s.emit(ConnStatus(ConnState.FAILED, 10, None, "Error 111 connecting")); sc.run_all()
    text, kind, retry, stop = banner(v)
    assert "after 10 attempts" in text and "Error 111 connecting" in text and kind == "error" and retry and not stop
    assert ("set_connection_state", ("disconnected", "Disconnected")) in v.calls


def test_buttons_call_the_session():
    p, v, s, sc = mk()
    p.on_retry_now_clicked(); p.on_stop_reconnect_clicked()
    assert s.calls2 == ["retry_now", "stop"]


def test_reconnected_rescans_reopens_selected_value_and_toasts():
    p, v, s, sc = mk()
    p.on_key_selected(b"a", "string", -1)
    s.emit(ConnStatus(ConnState.RECONNECTING, 1, 1.0)); sc.run_all()
    n = len(s.scans)
    s.emit(ConnStatus(ConnState.CONNECTED, 0, None, "", 2)); sc.run_all()
    assert banner(v)[0] == "✓ Reconnected" and v.last("set_stale") == (False,)
    assert len(s.scans) == n + 1 and s.opens[-1] == b"a"          # rescan from cursor 0, same pattern; value re-read
    sc.run_all()                                                  # the toast clears later
    assert banner(v)[0] == ""


def test_select_while_disconnected_issues_no_command_and_stale_countdown_is_cancelled():
    p, v, s, sc = mk()
    s.emit(ConnStatus(ConnState.RECONNECTING, 1, 5.0)); sc.run_all()
    p.on_key_selected(b"a", "string", -1)
    assert v.panel.calls[-1][0] == "show_message" and not getattr(s, "opens", [])
    s.emit(ConnStatus(ConnState.STOPPED, 1, None, "x")); sc.run_all()
    texts = [a[0] for n, a in v.calls if n == "set_reconnect_banner"]
    sc.run_all(); assert [a[0] for n, a in v.calls if n == "set_reconnect_banner"] == texts   # no more ticks


def test_scan_interrupted_by_loss_is_dropped_and_marked_partial():
    p, v, s, sc = mk()
    p.on_scan_clicked("")
    s.emit(ConnStatus(ConnState.RECONNECTING, 1, 1.0)); sc.run_all()
    s.resolve(ConnectionLost("gone"))                             # the in-flight scan page fails late
    assert v.prog[3] == "Connection lost: scan interrupted (partial)"


def _lose_and_return(p, v, s, sc):
    s.emit(ConnStatus(ConnState.RECONNECTING, 1, 1.0)); sc.run_all()
    s.emit(ConnStatus(ConnState.CONNECTED, 0, None, "", 2)); sc.run_all()


def _end_rescan(s, page):
    s.resolve(page)                       # the scan page (its future was issued first)
    s.pending.pop(0)                      # the value re-read, not needed here
    s.resolve({0: len(page.keys)})        # keyspace


def test_selection_is_highlighted_again_after_the_rescan_ends():
    p, v, s, sc = mk()
    v.select_key = lambda k, scroll=True: ("hash", 90) if k == b"a" else None
    p.on_key_selected(b"a", "string", -1); s.pending.pop(0).set_exception(ConnectionError("lost"))   # the in-flight read dies with the link
    _lose_and_return(p, v, s, sc)
    assert "select_key" not in v.names()                         # not before the rescan finished
    _end_rescan(s, ScanPage(0, [b"a"], ["hash"], [90]))
    assert v.last("show_selected")[0].startswith("a    hash")


def test_user_choice_during_the_rescan_wins_over_the_restore():
    p, v, s, sc = mk()
    seen = []
    v.select_key = lambda k, scroll=True: seen.append(k) or ("string", -1)
    p.on_key_selected(b"a", "string", -1); s.pending.pop(0).set_exception(ConnectionError("lost"))   # the in-flight read dies with the link
    _lose_and_return(p, v, s, sc)
    p.on_key_selected(b"b", "string", -1)                         # the user picks another key mid-scan
    _end_rescan(s, ScanPage(0, [b"a", b"b"], ["string"] * 2, [-1, -1]))
    assert seen == [b"b"]                       # the list is re-highlighted on what the user chose last


def test_key_gone_after_reconnect_says_not_in_the_list():
    p, v, s, sc = mk()
    p.on_key_selected(b"a", "string", -1); s.pending.pop(0).set_exception(ConnectionError("lost"))   # the in-flight read dies with the link
    _lose_and_return(p, v, s, sc)
    _end_rescan(s, ScanPage(0, [b"z"], ["string"], [-1]))
    assert v.last("show_selected")[0].endswith("not in the list")   # select_key returned None


def test_stale_chip_clears_on_reconnect_and_log_toggle_goes_to_the_log():
    p, v, s, sc = mk()
    s.emit(ConnStatus(ConnState.RECONNECTING, 1, 1.0)); sc.run_all()
    assert v.last("set_stale")[1].startswith("Stale · ")
    s.emit(ConnStatus(ConnState.CONNECTED, 0, None, "", 2)); sc.run_all()
    assert v.last("set_stale") == (False,)
    class L:
        n = 0
        def on_toggle(self): L.n += 1
        def on_opened(self): pass
        def close(self): pass
    p._log = L(); p.on_toggle_log(); assert L.n == 1


def test_scan_total_is_unknown_while_a_pattern_narrows_the_scan():
    p, v, s, sc = mk()
    p.on_scan_clicked("user:*")
    assert v.prog[1] is None and v.prog[2] is True
    p.on_clear_pattern()
    assert v.prog[1] == 1
