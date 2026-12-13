from concurrent.futures import Future

import pytest

from kelid.domain.profile import ConnectionProfile
from kelid.services.command_gate import CommandNotAllowed, check
from kelid.services.session import ScanPage, Session, SessionInfo, ValueData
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
    s = Session(ConnectionProfile(name="t"), lambda: "pw", opener=lambda p, pw: (c, 3, "Redis", "7.0"))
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
        self.profile = ConnectionProfile(name="t"); self.pending = []; self.closed = False; self.scans = []
    def _f(self): f = Future(); self.pending.append(f); return f
    def connect(self): return self._f()
    def switch_db(self, db): return self._f()
    def keyspace(self): return self._f()
    def read_value(self, key, typ, ttl): self.reads = getattr(self, "reads", []) + [(key, typ)]; return self._f()
    def scan_page(self, cursor, match, count): self.scans.append((cursor, match)); return self._f()
    def close(self): self.closed = True
    def resolve(self, value):
        f = self.pending.pop(0)
        f.set_exception(value) if isinstance(value, BaseException) else f.set_result(value)


class FakeBrowser:
    def __init__(self): self.calls = []; self.keys = []; self.ctrl = None; self.prog = None; self.sorted = True
    def __getattr__(self, n):
        def f(*a):
            self.calls.append((n, a))
            if n == "add_keys": self.keys += a[0]
            if n == "reset_keys": self.keys.clear()
            if n == "set_controls": self.ctrl = a
            if n == "show_progress": self.prog = a
            if n == "finish_keys": return self.sorted
        return f
    def names(self): return [c[0] for c in self.calls]


def immediate(fut, cb):
    fut.add_done_callback(lambda f: cb(f.exception() or f.result()))


INFO = SessionInfo("Redis", "7.0", 3, 0, 4, {0: 4, 3: 10})


class FakeEvents:
    def __init__(self): self.calls = []
    def on_state(self, pid, state, text): self.calls.append(("state", state, text))
    def on_databases(self, pid, dbs, cur): self.calls.append(("dbs", dbs, cur))


def mk():
    v, s = FakeBrowser(), ManualSession()
    p = BrowserPresenter(v, s, immediate, ConnectionProfile(name="t", env="prod"), FakeEvents())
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
    for c in ("GETRANGE", "HSCAN", "LRANGE", "ZRANGE", "XRANGE", "SSCAN"):
        check(c)
    for c in ("GETSET", "HSET", "LPUSH", "ZADD", "XADD", "GETDEL", "APPEND"):
        with pytest.raises(CommandNotAllowed):
            check(c)


def test_value_string_json_table_and_stale():
    p, v, s = mk()
    s.resolve(INFO); s.resolve(ScanPage(0, [], [], [])); s.resolve({0: 4})
    p.on_key_selected(b"cfg", "string", -1)
    assert ("show_value_loading", ("cfg  ·  string",)) in v.calls and s.reads[-1] == (b"cfg", "string")
    p.on_key_selected(b"h", "hash", 60)                           # newer selection wins
    s.resolve(ValueData(b"cfg", "string", -1, 7, ["value"], [[b'{"a":1}']]))     # stale: dropped
    assert "show_text_value" not in v.names()
    s.resolve(ValueData(b"h", "hash", 60, 2, ["field", "value"], [[b"f", b"v"], [b"g", "سلام".encode()]]))
    name, args = v.calls[-1]
    assert name == "show_table_value" and args[1] == ["field", "value"] and args[2][1] == ["g", "سلام"]
    assert "h  ·  hash  ·  2 items  ·  TTL 60s" == args[0]
    p.on_key_selected(b"cfg", "string", -1)
    s.resolve(ValueData(b"cfg", "string", -1, 7, ["value"], [[b'{"a":1}']]))
    assert v.calls[-1][0] == "show_text_value" and v.calls[-1][1][1] == '{\n  "a": 1\n}' and "JSON" in v.calls[-1][1][2]


def test_value_missing_error_other_and_clear():
    p, v, s = mk()
    s.resolve(INFO); s.resolve(ScanPage(0, [], [], [])); s.resolve({0: 4})
    p.on_key_selected(b"gone", "string", 5); s.resolve(ValueData(b"gone", "string", 5, 0, [], [], missing=True))
    assert v.calls[-1][0] == "show_value_error" and "no longer exists" in v.calls[-1][1][1]
    p.on_key_selected(b"k", "list", 5); s.resolve(RuntimeError("WRONGTYPE"))
    assert v.calls[-1][0] == "show_value_error"
    p.on_key_selected(b"m", "other", 5); assert v.calls[-1][0] == "show_value_error"
    p.on_folder_selected("a:"); assert v.calls[-1][0] == "clear_value"


def test_empty_results_state_and_clear():
    p, v, s = mk()
    s.resolve(INFO)
    s.resolve(ScanPage(0, [], [], [])); s.resolve({0: 4})
    assert v.calls[[c[0] for c in v.calls].index("show_empty")][1] == ("This database is empty.", False)
    p.on_scan_clicked("user:*"); s.resolve(ScanPage(0, [], [], []))
    name, args = [c for c in v.calls if c[0] == "show_empty"][-1]
    assert "user:*" in args[0] and args[1] is True
    p.on_clear_pattern()
    assert ("set_pattern", ("",)) in v.calls and s.scans[-1] == (0, None)
    s.resolve({0: 4}); s.resolve(ScanPage(0, [b"a"], ["string"], [-1]))
    assert [c for c in v.calls if c[0] == "show_empty"][-1][1][0] != "" and len([c for c in v.calls if c[0] == "show_empty"]) == 2
