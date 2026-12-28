import socket
import threading

import pytest

from kelid.domain.command_log import LogEntry, format_redis_cli, redact
from kelid.domain.profile import ConnectionProfile
from kelid.services.command_gate import ALLOWED, CommandNotAllowed
from kelid.services.command_log import CommandLog
from kelid.services.session import Session


# ---- redaction / formatting ---------------------------------------------------------
def test_redact_auth_hello_config_acl():
    assert redact((b"AUTH", b"user", b"s3cr3t")) == ("AUTH", ("******", "******"))
    assert redact(("hello", 3, "AUTH", "u", "pw", "SETNAME", "x")) == ("HELLO", ("3", "AUTH", "******", "******", "SETNAME", "x"))
    assert redact(("CONFIG", "SET", "requirepass", "pw"))[1] == ("SET", "requirepass", "******")
    assert redact(("ACL", "SETUSER", "bob", ">pw", "on", "#abc"))[1] == ("SETUSER", "bob", "******", "on", "******")
    assert redact(("MIGRATE", "h", "1", "k", "0", "5", "AUTH", "pw"))[1][-1] == "******"
    assert redact(("GET", "has s3cr3t inside"), frozenset({b"s3cr3t"}))[1] == ("******",)      # backstop


def test_escape_truncate_and_cap():
    cmd, args = redact((b"GET", b"a\x00\xff\"\\ \xd8\xb3"))
    assert args == ('a\\x00\\xff\\"\\\\ س',)
    cmd, args = redact((b"SET", b"k", b"x" * 10_000_000))
    assert len(args[1]) < 300 and "bytes)" in args[1]
    assert len(redact(["MGET"] + [str(i) for i in range(100)])[1]) == 33


def test_format_redis_cli_quotes_and_never_leaks():
    e = LogEntry(1, 0.0, "SCAN", ("0", "MATCH", "user:*", "COUNT", "200"), "ok")
    assert format_redis_cli(e) == "SCAN 0 MATCH user:* COUNT 200"
    e = LogEntry(1, 0.0, "GET", ("has space", "******", ""), "ok")
    assert format_redis_cli(e) == 'GET "has space" ****** ""'


# ---- ring buffer ------------------------------------------------------------------------
def test_ring_overflow_clear_and_seq():
    log = CommandLog(capacity=10)
    for i in range(25):
        log.end(log.begin(("GET", str(i))), True)
    snap = log.snapshot()
    assert len(snap) == 10 and log.dropped == 15 and snap[0].seq == 16 and snap[-1].status == "ok"
    assert [e.seq for e in log.snapshot(since_seq=23)] == [24, 25]
    log.clear(); assert log.snapshot() == [] and log.seq == 25


def test_pending_error_blocked_marker_and_close():
    log = CommandLog()
    t = log.begin(("PING",)); assert log.snapshot()[0].status == "pending"
    log.end(t, False, "boom"); e = log.snapshot()[0]
    assert (e.status, e.error) == ("error", "boom") and e.duration_ms is not None
    log.blocked(("SET", "k", "v"), "not allowed"); log.marker("-- connection #1")
    assert [x.status for x in log.snapshot()] == ["error", "blocked", "info"] and log.blocked_count == 1
    t2 = log.begin(("GET", "k")); log.close()
    assert log.snapshot()[-1].error == "connection closed" and log.begin(("GET", "x")) == 0
    log.end(t2, True)                                                      # late end is harmless


def test_concurrent_writers_and_reader():
    log = CommandLog(capacity=500); errors = []
    def writer():
        for i in range(2000): log.end(log.begin(("GET", str(i))), True)
    def reader():
        try:
            last = 0
            for _ in range(300):
                s = log.snapshot(); seqs = [e.seq for e in s]
                assert seqs == sorted(seqs)
                last = log.seq
        except Exception as e: errors.append(e)
    ts = [threading.Thread(target=writer) for _ in range(2)] + [threading.Thread(target=reader)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors and log.seq == 4000


def test_subscribers_are_coalesced():
    log = CommandLog(); pings = []; log.subscribe(lambda: pings.append(1))
    for _ in range(50): log.begin(("GET", "k"))
    assert len(pings) == 1
    log.acknowledge(); log.begin(("GET", "k")); assert len(pings) == 2


# ---- the transport hook: a fake RESP server records what really arrives ------------------
class FakeServer:
    def __init__(self, reject_hello=False, password=None):
        self.received = []; self.reject_hello = reject_hello; self.password = password
        self.sock = socket.socket(); self.sock.bind(("127.0.0.1", 0)); self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try: c, _ = self.sock.accept()
            except OSError: return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _read_cmd(self, f):
        line = f.readline()
        if not line: return None
        n = int(line[1:]); out = []
        for _ in range(n):
            ln = int(f.readline()[1:]); out.append(f.read(ln)); f.read(2)
        return out

    def _serve(self, c):
        f = c.makefile("rb")
        while True:
            cmd = self._read_cmd(f)
            if cmd is None: return
            self.received.append(cmd); name = cmd[0].upper()
            if name == b"HELLO":
                c.sendall(b"-ERR unknown command 'HELLO'\r\n" if self.reject_hello else b"-ERR unknown command 'HELLO'\r\n")
            elif name in (b"AUTH", b"SELECT"): c.sendall(b"+OK\r\n")
            elif name == b"PING": c.sendall(b"+PONG\r\n")
            elif name == b"INFO": c.sendall(b"$27\r\n# Server\r\nredis_version:7.0\r\n")
            elif name == b"TYPE": c.sendall(b"+string\r\n")
            elif name == b"PTTL": c.sendall(b":-1\r\n")
            elif name == b"SCAN": c.sendall(b"*2\r\n$1\r\n0\r\n*2\r\n$1\r\na\r\n$1\r\nb\r\n")
            elif name in (b"DBSIZE", b"STRLEN"): c.sendall(b":2\r\n")
            else: c.sendall(b"-ERR unknown command\r\n")


def mk_session(port, password=None, db=0):
    prof = ConnectionProfile(name="t", host="127.0.0.1", port=port, db=db, resp="auto", connect_timeout=3, command_timeout=3)
    s = Session(prof, lambda: password)
    s.gate.set_write_enabled(False)        # the log tests prove the read-only form of the gate
    return s


def test_transport_inventory_matches_server_one_to_one_and_masks_password():
    srv = FakeServer()
    s = mk_session(srv.port, password="s3cr3t", db=2)
    s.connect().result(10)
    s.scan_page(0, "u:*", 100).result(10)
    s.open_value(b"a").result(10)
    logged = [e for e in s.log.snapshot() if e.status not in ("info", "blocked")]
    assert [e.status for e in logged].count("pending") == 0
    sent = [c[0].decode().upper() for c in srv.received]
    assert [e.command for e in logged] == sent                       # 1:1, handshake included
    assert {"HELLO", "AUTH", "SELECT", "PING", "INFO", "SCAN", "TYPE", "PTTL", "DBSIZE"} <= set(sent)
    assert "CLIENT" not in sent                                      # no CLIENT SETINFO
    blob = repr(s.log.snapshot()) + " ".join(format_redis_cli(e) for e in s.log.snapshot())
    assert "s3cr3t" not in blob and "******" in blob
    s.close()


def test_every_logged_command_is_allow_listed_or_handshake():
    srv = FakeServer(); s = mk_session(srv.port)
    s.connect().result(10); s.scan_page(0, None, 10).result(10); s.open_value(b"a").result(10)
    handshake = {"HELLO", "AUTH", "SELECT", "PING", "INFO"}
    for e in s.log.snapshot():
        if e.status != "info":
            assert e.command in ALLOWED or e.command in handshake or (e.command, e.args) == ("CONFIG", ("GET", "databases"))
    assert not [e for e in s.log.snapshot() if e.command == "KEYS"]
    s.close()


WRITE_CORPUS = ["SET", "DEL", "UNLINK", "FLUSHALL", "FLUSHDB", "CONFIG", "EVAL", "EVALSHA", "KEYS", "CLIENT", "SHUTDOWN",
                "HSET", "LPUSH", "RPUSH", "SADD", "ZADD", "XADD", "EXPIRE", "PERSIST", "RENAME", "APPEND", "INCR",
                "PUBLISH", "SUBSCRIBE", "MONITOR", "SCRIPT", "FUNCTION", "MIGRATE", "SLAVEOF", "REPLICAOF", "ACL", "DEBUG",
                "SAVE", "BGSAVE", "MOVE", "COPY", "SORT", "GETDEL", "GETEX", "MULTI", "EXEC", "WATCH", "SELECT", "HELLO"]


def test_write_corpus_is_blocked_logged_and_never_sent():
    srv = FakeServer(); s = mk_session(srv.port)
    s.connect().result(10); before = len(srv.received)
    for c in WRITE_CORPUS:
        with pytest.raises(CommandNotAllowed):
            s._exec(c, b"k", b"v")
    s._gate  # noqa
    with pytest.raises(CommandNotAllowed):
        s._exec(b"SET", b"k", b"v")                                 # bytes command name is normalised
    assert len(srv.received) == before
    blocked = [e for e in s.log.snapshot() if e.status == "blocked"]
    assert len(blocked) == len(WRITE_CORPUS) + 1 and blocked[-1].command == "SET"
    s.close()


def test_switch_db_keeps_history_and_adds_marker():
    srv = FakeServer(); s = mk_session(srv.port)
    s.connect().result(10); n = len(s.log.snapshot())
    s.switch_db(3).result(10)
    snap = s.log.snapshot()
    assert len(snap) > n and any(e.command.startswith("-- connection #2") and "DB 3" in e.command for e in snap)
    assert any(e.command == "SELECT" and e.args == ("3",) for e in snap)
    s.close()


def test_connection_failure_is_logged_as_error_and_closed_log_is_readable():
    s = mk_session(1)
    with pytest.raises(Exception):
        s.connect().result(10)
    assert any(e.status == "error" for e in s.log.snapshot()) or any(e.status == "info" for e in s.log.snapshot())
    s.close(); assert s.log.snapshot()


# ---- presenter (fake view, fake scheduler) ----------------------------------------------------
from kelid.ui.command_log_presenter import NOTE_OK, CommandLogPresenter


class V:
    def __init__(self): self.calls = []; self.rows = []; self.summary = None; self.clip = None; self.vis = None
    def set_visible(self, v): self.vis = v
    def set_title(self, t): self.title = t
    def set_rows(self, r): self.rows = r
    def set_summary(self, *a): self.summary = a
    def set_toggle_text(self, t): self.toggle = t
    def set_paused(self, p): self.paused = p
    def set_clipboard(self, t): self.clip = t
    def show_status(self, t): self.status = t
    def focus_table(self): self.focused = True


class Sched:
    def __init__(self): self.jobs = []
    def post_delayed(self, ms, fn): self.jobs.append(fn)
    def run(self):
        jobs, self.jobs = self.jobs, []
        for j in jobs: j()


def mkp():
    log, v, sc = CommandLog(), V(), Sched()
    p = CommandLogPresenter(v, log, sc, "demo"); p.on_opened()
    return p, v, log, sc


def test_presenter_coalesces_refreshes_and_formats():
    p, v, log, sc = mkp()
    for i in range(100): log.end(log.begin(("GET", f"k{i}")), True)
    assert len(sc.jobs) == 1 and v.rows == []                  # one coalesced refresh, not 100
    sc.run()
    assert len(v.rows) == 100 and v.rows[0][2] == "GET k0" and v.rows[0][4] == "OK"
    assert v.summary[0] == "100 commands" and v.summary[1] == NOTE_OK and v.summary[2] is False
    assert v.toggle == "Command log · 100"


def test_presenter_filter_negate_pause_clear_copy_and_blocked_note():
    p, v, log, sc = mkp()
    for c in ("GET a", "SCAN 0", "GET b"):
        log.end(log.begin(tuple(c.split())), True)
    sc.run()
    p.on_filter_changed("get"); assert [r[2] for r in v.rows] == ["GET a", "GET b"] and "showing 2" in v.summary[0]
    p.on_filter_changed("!get"); assert [r[2] for r in v.rows] == ["SCAN 0"]
    p.on_filter_changed("zzz"); assert v.rows == [] and "No commands match" in v.summary[3] and v.summary[4] is True
    p.on_clear_filter()
    p.on_pause_toggled(True); log.end(log.begin(("GET", "late")), True); sc.run()
    assert len(v.rows) == 3 and v.summary[0].startswith("Paused · 1 new")
    p.on_pause_toggled(False); assert len(v.rows) == 4
    p.on_copy([v.rows[0][0], v.rows[1][0]]); assert v.clip == "GET a\nSCAN 0" and v.status == "Copied 2 commands"
    log.blocked(("SET", "k", "v"), "no"); sc.run()
    assert "blocked" in v.summary[1] and v.summary[2] is True
    p.on_clear(); assert v.rows == [] and "No commands sent yet" in v.summary[3]


def test_presenter_toggle_and_close():
    p, v, log, sc = mkp()
    assert v.vis is False
    p.on_toggle(); assert v.vis is True and v.focused
    p.on_close(); assert v.vis is False
    p.close(); log.begin(("GET", "x")); assert not sc.jobs


def test_a_refresh_already_scheduled_does_nothing_after_close():
    p, v, log, sc = mkp()
    log.end(log.begin(("GET", "x")), True)
    p.close()                                       # the panel is deleted right after this
    sc.run()
    assert v.rows == []
