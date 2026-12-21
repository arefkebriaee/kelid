from concurrent.futures import Future

import pytest

from kelid.domain.profile import ConnectionProfile
from kelid.services.command_gate import CommandNotAllowed, check
from kelid.domain.paging import Page
from kelid.services.session import ScanPage, Session, SessionInfo, ValueHead
from kelid.ui.value_panel_presenter import ValuePanelPresenter
from kelid.ui.browser_presenter import MAX_KEYS, BrowserPresenter


def test_gate_allows_reads_blocks_writes():
    for c in ("scan", "TYPE", "pttl", "DBSIZE", "INFO"):
        check(c)
    for c in ("SET", "DEL", "FLUSHALL", "CONFIG", "EVAL", "PUBLISH", "SUBSCRIBE", "UNLINK", "EXPIRE"):
        with pytest.raises(CommandNotAllowed):
            check(c)


class FakePipe:
    def __init__(self, c): self.c = c; self.q = []
    def execute_command(self, *a): self.q.append(a)
    def execute(self, raise_on_error=False):
        out = []
        for a in self.q:
            out.append(b"hash" if a[0] == "TYPE" else 5000)
        return out


class FakeClient:
    def __init__(self): self.sent = []
    def execute_command(self, *a):
        self.sent.append(a)
        if a[0] == "DBSIZE": return 3
        if a[0] == "INFO": return {"db0": {"keys": 3, "expires": 1}, "db4": {"keys": 9, "expires": 0}}
        if a[0] == "SCAN": return (0, [b"a:1", b"b"])
        raise AssertionError(a)
    def pipeline(self, transaction=False): return FakePipe(self)
    def close(self): pass


def test_session_scan_uses_gate_and_meta():
    c = FakeClient()
    s = Session(ConnectionProfile(name="t"), lambda: "pw", opener=lambda p, pw, log=None: (c, 3, "Redis", "7.0"))
    info = s.connect().result(5)
    assert (info.product, info.dbsize, info.protocol) == ("Redis", 3, 3)
    assert info.databases == {0: 3, 4: 9}
    page = s.scan_page(0, "a:*", 500).result(5)
    assert page.keys == [b"a:1", b"b"] and page.types == ["hash", "hash"] and page.ttls == [5, 5]
    assert ("SCAN", 0, "MATCH", "a:*", "COUNT", 500) in c.sent
    s.close()
    with pytest.raises(RuntimeError):
        s.dbsize().result(1)


class ManualSession:
    """Futures are resolved by the test, one at a time."""
    def __init__(self):
        self.profile = ConnectionProfile(name="t"); self.pending = []; self.closed = False; self.scans = []; self.info = None
    def _f(self): f = Future(); self.pending.append(f); return f
    def connect(self): return self._f()
    def switch_db(self, db): return self._f()
    def keyspace(self): return self._f()
    def open_value(self, key): self.opens = getattr(self, "opens", []) + [key]; return self._f()
    def get_range(self, key, start, length): self.ranges = getattr(self, "ranges", []) + [(key, start, length)]; return self._f()
    def read_page(self, key, typ, cursor, count, seen=None): self.pages = getattr(self, "pages", []) + [(key, typ, cursor)]; return self._f()
    def scan_page(self, cursor, match, count): self.scans.append((cursor, match)); return self._f()
    def close(self): self.closed = True
    def resolve(self, value):
        f = self.pending.pop(0)
        f.set_exception(value) if isinstance(value, BaseException) else f.set_result(value)


class FakeBrowser:
    def __init__(self): self.calls = []; self.keys = []; self.ctrl = None; self.prog = None; self.sorted = True; self.counts = {}; self.shown = None
    def __getattr__(self, n):
        def f(*a):
            self.calls.append((n, a))
            if n == "add_keys": self.keys += a[0]
            if n == "reset_keys": self.keys.clear()
            if n == "set_controls": self.ctrl = a
            if n == "show_progress": self.prog = a
            if n == "finish_keys": return self.sorted
            if n == "apply_view": self.applied = a; return self.sorted
            if n == "type_counts": return self.counts
            if n == "shown_count": return self.shown if self.shown is not None else len(self.keys)
        return f
    def names(self): return [c[0] for c in self.calls]
    def last(self, name): return [a for c, a in self.calls if c == name][-1]


def immediate(fut, cb):
    fut.add_done_callback(lambda f: cb(f.exception() or f.result()))


INFO = SessionInfo("Redis", "7.0", 3, 0, 4, {0: 4, 3: 10})


class FakeEvents:
    def __init__(self): self.calls = []
    def on_state(self, pid, state, text): self.calls.append(("state", state, text))
    def on_databases(self, pid, dbs, cur, more=0): self.calls.append(("dbs", dbs, cur) if not more else ("dbs", dbs, cur, more))


class FakePanel:
    def __init__(self): self.calls = []
    def __getattr__(self, n):
        def f(*a): self.calls.append((n, a))
        return f
    def names(self): return [c[0] for c in self.calls]


def mk():
    v, s = FakeBrowser(), ManualSession()
    panel = FakePanel()
    vp = ValuePanelPresenter(panel, s, immediate)
    p = BrowserPresenter(v, s, immediate, ConnectionProfile(name="t", env="prod"), FakeEvents(), vp)
    v.panel = panel
    p.on_opened()
    p.ev = p._events
    return p, v, s


def test_connect_then_paged_scan():
    p, v, s = mk()
    s.resolve(INFO)                         # connect ok -> first scan page requested
    assert s.scans == [(0, None)] and v.ctrl == (False, True)
    s.resolve(ScanPage(7, [b"a"], ["string"], [-1]))
    assert s.scans[-1] == (7, None) and v.keys == [b"a"]
    s.resolve(ScanPage(0, [b"b"], ["set"], [9]))
    assert v.keys == [b"a", b"b"] and v.prog[:3] == (2, 4, False) and v.ctrl == (True, False)
    assert "finish_keys" in v.names()


def test_connect_failure_is_classified_and_retry():
    p, v, s = mk()
    s.resolve(ConnectionRefusedError("Error 111 connecting to h:1. Connection refused."))
    assert ("set_connection_state", ("failed", "connection refused")) in v.calls
    assert ("state", "failed", "connection refused") in p.ev.calls
    assert v.ctrl == (False, False)
    p.on_retry_clicked(); s.resolve(INFO); assert s.scans


def test_stop_drops_stale_page_and_pattern_rescan():
    p, v, s = mk()
    s.resolve(INFO); s.resolve(ScanPage(7, [b"a"], ["string"], [-1]))
    p.on_stop_clicked()
    assert v.ctrl == (True, False)
    n = len(v.keys)
    s.resolve(ScanPage(9, [b"zzz"], ["string"], [-1]))      # in-flight page arrives after Stop
    assert len(v.keys) == n
    p.on_scan_clicked("user:*")
    assert s.scans[-1] == (0, "user:*") and v.keys == []


def test_scan_error_and_cap_and_close():
    p, v, s = mk()
    s.resolve(INFO); s.resolve(RuntimeError("boom"))
    assert "show_scan_error" in v.names() and v.ctrl == (True, False)
    p.on_scan_clicked("")
    big = [b"k"] * MAX_KEYS
    s.resolve(ScanPage(5, big, ["string"] * MAX_KEYS, [-1] * MAX_KEYS))
    assert "Stopped at" in v.prog[3]
    p.on_closed(); assert s.closed


def test_db_switch():
    p, v, s = mk()
    s.resolve(INFO); s.resolve(ScanPage(0, [], [], [])); s.resolve({0: 4})
    p.on_db_changed(2)
    assert v.keys == [] and v.ctrl == (False, False)
    s.resolve(SessionInfo("Redis", "7.0", 3, 2, 1, {2: 1}))
    assert ("dbs", [(2, 1)], 2) in p.ev.calls and s.scans[-1] == (0, None)


def test_databases_listed_and_refreshed():
    p, v, s = mk()
    s.resolve(INFO)
    assert ("dbs", [(0, 4), (3, 10)], 0) in p.ev.calls
    s.resolve(ScanPage(0, [], [], []))          # scan finished -> keyspace refresh requested
    s.resolve({0: 5, 3: 10, 9: 1})
    assert p.ev.calls[-1] == ("dbs", [(0, 5), (3, 10), (9, 1)], 0)


def test_gate_allows_value_reads_only():
    for c in ("GETRANGE", "HSCAN", "LRANGE", "ZRANGE", "XRANGE", "SSCAN", "HLEN", "SCARD", "ZCARD", "LLEN"):
        check(c)
    for c in ("GETSET", "HSET", "LPUSH", "ZADD", "XADD", "GETDEL", "APPEND"):
        with pytest.raises(CommandNotAllowed):
            check(c)


def test_empty_results_state_and_clear():
    p, v, s = mk()
    s.resolve(INFO)
    s.resolve(ScanPage(0, [], [], [])); s.resolve({0: 4})
    assert v.calls[[c[0] for c in v.calls].index("show_empty")][1] == ("This database is empty.", "")
    p.on_scan_clicked("user:*"); s.resolve(ScanPage(0, [], [], []))
    name, args = [c for c in v.calls if c[0] == "show_empty"][-1]
    assert "user:*" in args[0] and args[1] == "pattern"
    p.on_clear_pattern()
    assert ("set_pattern", ("",)) in v.calls and s.scans[-1] == (0, None)
    s.resolve({0: 4}); s.resolve(ScanPage(0, [b"a"], ["string"], [-1]))
    assert [c for c in v.calls if c[0] == "show_empty"][-1][1][0] != "" and len([c for c in v.calls if c[0] == "show_empty"]) == 2


def _loaded(p, v, s, keys=(b"a", b"b", b"c")):
    s.resolve(INFO)
    s.resolve(ScanPage(0, list(keys), ["string", "hash", "hash"][:len(keys)], [-1] * len(keys)))
    s.resolve({0: 4})


def test_sort_default_alpha_and_type_mode_shows_chips():
    p, v, s = mk()
    _loaded(p, v, s)
    assert v.calls[[c[0] for c in v.calls].index("finish_keys")][1] == ("alpha", [])
    n = len(s.scans)
    v.counts = {"string": 1, "hash": 2}
    p.on_sort_changed("type")
    assert v.applied == ("type", [], True) and len(s.scans) == n          # client-side: no rescan
    assert [c for c in v.calls if c[0] == "set_type_filters"][-1][1] == ([], {"string": 1, "hash": 2}, True)
    p.on_sort_changed("alpha")
    assert [c for c in v.calls if c[0] == "set_type_filters"][-1][1][2] is False


def test_type_toggle_filters_without_rescan_and_clears_selection():
    p, v, s = mk()
    _loaded(p, v, s)
    p.on_sort_changed("type"); n = len(s.scans)
    p.on_key_selected(b"b", "hash", -1)
    p.on_type_toggled("hash", True)
    assert v.applied == ("type", ["hash"], True) and len(s.scans) == n
    assert v.calls[-1][0] in ("show_progress", "show_tree") and "show_hint" in v.panel.names()
    p.on_type_toggled("string", True)
    assert v.applied[1] == ["hash", "string"]


def test_filter_hiding_everything_shows_types_empty_state():
    p, v, s = mk()
    _loaded(p, v, s)
    p.on_sort_changed("type"); v.shown = 0
    p.on_type_toggled("list", True)
    name, args = [c for c in v.calls if c[0] == "show_empty"][-1]
    assert "list" in args[0] and args[1] == "types"
    v.shown = None
    p.on_empty_action()
    assert v.applied[1] == [] and v.calls[-1][0] == "show_tree"


def test_sort_change_mid_scan_is_not_ordered_and_pattern_rescan_keeps_state():
    p, v, s = mk()
    s.resolve(INFO); s.resolve(ScanPage(7, [b"a"], ["string"], [-1]))
    p.on_sort_changed("type")
    assert v.applied == ("type", [], False)
    s.resolve(ScanPage(0, [b"b"], ["hash"], [-1]))
    assert [c for c in v.calls if c[0] == "finish_keys"][-1][1] == ("type", [])
    p.on_type_toggled("hash", True)
    p.on_scan_clicked("x:*")
    s.resolve({0: 4}) if s.pending else None
    p.on_stop_clicked()
    assert [c for c in v.calls if c[0] == "finish_keys"][-1][1] == ("type", ["hash"])


def test_db_switch_resets_filters_but_keeps_sort():
    p, v, s = mk()
    _loaded(p, v, s)
    p.on_sort_changed("type"); p.on_type_toggled("hash", True)
    p.on_db_changed(2)
    sf = [c for c in v.calls if c[0] == "set_type_filters"][-1][1]
    assert sf == ([], {}, True)


class PagerClient:
    """Fake redis client for Session.open_value / read_page / get_range."""
    def __init__(self, data): self.data = data; self.sent = []
    def execute_command(self, *a):
        self.sent.append(a)
        return self.data[a[0]](*a[1:])
    def pipeline(self, transaction=False):
        c = self
        class P:
            def __init__(s): s.q = []
            def execute_command(s, *a): s.q.append(a)
            def execute(s, raise_on_error=False): return [c.execute_command(*a) for a in s.q]
        return P()
    def close(self): pass


def session_with(data):
    c = PagerClient(data)
    s = Session(ConnectionProfile(name="t"), lambda: None, opener=lambda p, pw, log=None: (c, 3, "Redis", "7.0"))
    s._client = c
    from kelid.services.reconnect import ConnState
    s._state = ConnState.CONNECTED
    return s, c


def test_open_value_uses_type_none_for_missing_and_unknown_types():
    s, c = session_with({"TYPE": lambda k: b"none", "PTTL": lambda k: -2})
    assert s.open_value(b"k").result(5).type == "none"
    s2, _ = session_with({"TYPE": lambda k: b"ReJSON-RL", "PTTL": lambda k: -1})
    h = s2.open_value(b"k").result(5); assert (h.type, h.raw_type) == ("other", "ReJSON-RL")
    s3, c3 = session_with({"TYPE": lambda k: b"hash", "PTTL": lambda k: 1500, "HLEN": lambda k: 42})
    h = s3.open_value(b"k").result(5); assert (h.type, h.ttl, h.size) == ("hash", 2, 42)


def test_read_page_hash_dedup_and_short_pages():
    pages = iter([(5, [b"a", b"1", b"b", b"2"]), (0, [b"b", b"2", b"c", b"3"])])
    s, c = session_with({"HLEN": lambda k: 3, "HSCAN": lambda k, cur, *a: next(pages)})
    page = s.read_page(b"h", "hash", 0, 500).result(5)
    assert page.rows == [[b"a", b"1"], [b"b", b"2"], [b"c", b"3"]] and page.next_cursor is None and page.total == 3
    assert ("HSCAN", b"h", 0, "COUNT", 500) in c.sent


def test_read_page_list_zset_offsets_and_exact_scores():
    s, c = session_with({"LLEN": lambda k: 5, "LRANGE": lambda k, a, b: [b"x", b"y"]})
    p = s.read_page(b"l", "list", 2, 2).result(5)
    assert p.rows == [[b"2", b"x"], [b"3", b"y"]] and p.next_cursor == 4 and ("LRANGE", b"l", 2, 3) in c.sent
    s2, c2 = session_with({"ZCARD": lambda k: 2, "ZRANGE": lambda k, a, b, w: [[b"m", float("inf")], [b"n", 0.1]]})
    p = s2.read_page(b"z", "zset", 0, 500).result(5)
    assert p.rows == [[b"m", b"inf"], [b"n", b"0.1"]] and p.next_cursor is None


def test_get_range_bounds():
    s, c = session_with({"GETRANGE": lambda k, a, b: b"xyz"})
    assert s.get_range(b"k", 10, 3).result(5) == b"xyz" and ("GETRANGE", b"k", 10, 12) in c.sent


def test_every_database_is_listed_including_empty_ones():
    p, v, s = mk()
    s.resolve(SessionInfo("Redis", "7.0", 3, 0, 4, {0: 4, 3: 10}, 6))
    assert ("dbs", [(0, 4), (1, 0), (2, 0), (3, 10), (4, 0), (5, 0)], 0) in p.ev.calls


def test_a_huge_database_count_lists_the_first_256_and_the_ones_with_keys():
    p, v, s = mk()
    s.resolve(SessionInfo("Redis", "7.0", 3, 0, 4, {0: 4, 900: 2}, 1000))
    rows = [c for c in p.ev.calls if c[0] == "dbs"][-1]
    assert len(rows[1]) == 257 and rows[1][-1] == (900, 2) and rows[3] == 1000 - 257


def test_keyspace_refresh_keeps_the_empty_databases_listed():
    p, v, s = mk()
    s.resolve(SessionInfo("Redis", "7.0", 3, 0, 4, {0: 4}, 3))
    s.resolve(ScanPage(0, [], [], []))
    s.resolve({0: 4})                               # the keyspace refresh after the scan
    assert [c for c in p.ev.calls if c[0] == "dbs"][-1] == ("dbs", [(0, 4), (1, 0), (2, 0)], 0)


def test_refused_database_switch_goes_back_to_the_old_database():
    p, v, s = mk()
    s.resolve(INFO); s.resolve(ScanPage(0, [], [], []))
    p.on_db_changed(5)
    s.info = INFO                                     # the session went back to DB 0 after the refusal
    s.pending.pop().set_exception(RuntimeError("ERR DB index is out of range"))
    assert ("show_notice", ("Cannot open DB 5: The database index is not available on this server.",)) in v.calls
    assert ("state", "failed", "") not in p.ev.calls and p.ev.calls[-1][0] == "dbs"
