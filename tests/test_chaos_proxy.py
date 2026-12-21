"""Session / reconnect behaviour against a REAL server behind an in-process TCP chaos proxy.

The proxy listens on a free loopback port (chosen by the OS) and forwards to the throwaway server
(KELID_TEST_REDIS, default 127.0.0.1:6391; loopback only, never 6379). It can, per matching command:
  drop     forward part of the reply, then close (FIN)        reset     RST the client, forward nothing
  truncate forward part of the reply, then go silent          delay     hold the reply back for N seconds
  blackhole swallow the reply entirely
and it can stop accepting connections. It records every command the client sends, so the tests can
prove that Kelid never replays a command after a reconnect.

Determinism: the session's reconnect timer is a manual scheduler (the test fires it), every wait is
a bounded poll, and every future is resolved with a hard timeout. Data lives under a unique key prefix
and only those keys are deleted.
"""
from __future__ import annotations

import os
import socket
import struct
import threading
import time
import uuid
from concurrent.futures import Future

import pytest

redis = pytest.importorskip("redis")

from kelid.domain.profile import ConnectionProfile
from kelid.services.reconnect import BackoffPolicy, ConnectionLost, ConnState
from kelid.services.session import Session
from kelid.ui.browser_presenter import BrowserPresenter
from kelid.ui.value_panel_presenter import ValuePanelPresenter

ADDR = os.environ.get("KELID_TEST_REDIS", "127.0.0.1:6391")
UP_HOST, _, _p = ADDR.rpartition(":")
UP_PORT = int(_p or 0)
DB = 15
TIMEOUT = 15                     # hard cap on every wait / future in this module (seconds)
CMD_TIMEOUT = 1.0                # the sessions' socket timeout, so a stalled reply fails fast


def _reachable() -> bool:
    if UP_HOST not in ("127.0.0.1", "localhost", "::1") or UP_PORT in (0, 6379):
        return False
    try:
        with socket.create_connection((UP_HOST, UP_PORT), timeout=1.0) as s:
            s.settimeout(1.0)
            s.sendall(b"PING\r\n")
            return s.recv(16).startswith(b"+PONG")
    except OSError:
        return False


if not _reachable():
    pytest.skip(f"throwaway Redis/Valkey at {ADDR} is not reachable (or not loopback)", allow_module_level=True)


# =============================================================================================
# the chaos proxy
# =============================================================================================
def parse_commands(buf: bytearray) -> list[tuple[bytes, ...]]:
    """Pop every complete RESP array-of-bulk-strings command off the front of buf."""
    out = []
    while buf[:1] == b"*":
        end = buf.find(b"\r\n")
        if end < 0:
            break
        n, pos, args = int(buf[1:end]), end + 2, []
        ok = True
        for _ in range(n):
            e = buf.find(b"\r\n", pos)
            if e < 0 or buf[pos:pos + 1] != b"$":
                ok = False
                break
            ln = int(buf[pos + 1:e])
            if len(buf) < e + 2 + ln + 2:
                ok = False
                break
            args.append(bytes(buf[e + 2:e + 2 + ln]))
            pos = e + 2 + ln + 2
        if not ok:
            break
        del buf[:pos]
        out.append(tuple(args))
    return out


class _Conn:
    def __init__(self, cid: int, client: socket.socket, upstream: socket.socket):
        self.id, self.client, self.upstream = cid, client, upstream
        self.action: tuple[str, float] | None = None
        self.silent = False
        self.closed = threading.Event()


class ChaosProxy:
    def __init__(self):
        self.lsock = socket.socket()
        self.lsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.lsock.bind(("127.0.0.1", 0))            # a free port picked by the OS: never a fixed one
        self.lsock.listen(16)
        self.port = self.lsock.getsockname()[1]
        assert self.port not in (6379, UP_PORT)
        self._lock = threading.Lock()
        self.commands: list[tuple[int, tuple[bytes, ...]]] = []   # (connection id, command)
        self.conns: list[_Conn] = []
        self.accepted = 0
        self.rules: list[list] = []                  # [predicate, action, param]  (one-shot)
        self.refusing = False
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=self._accept_loop, daemon=True)]
        self._threads[0].start()

    # ---- test API
    def arm(self, predicate, action: str, param: float = 0.0) -> None:
        with self._lock:
            self.rules.append([predicate, action, param])

    def refuse(self, on: bool = True) -> None:
        """Stop serving new connections (they are accepted and closed at once) and optionally kill live ones."""
        self.refusing = on

    def kill_all(self) -> None:
        with self._lock:
            conns = list(self.conns)
        for c in conns:
            self._close(c)

    def names(self, since: int = 0) -> list[bytes]:
        with self._lock:
            return [c[0].upper() for _, c in self.commands[since:]]

    def mark(self) -> int:
        with self._lock:
            return len(self.commands)

    def count(self, pred) -> int:
        with self._lock:
            return sum(1 for _, c in self.commands if pred(c))

    def close(self) -> None:
        self._stop.set()
        try:
            self.lsock.shutdown(socket.SHUT_RDWR)        # wakes the blocked accept() (close() alone does not on Linux)
        except OSError:
            pass
        try:
            self.lsock.close()
        except OSError:
            pass
        self.kill_all()
        for t in self._threads:
            t.join(2)

    # ---- internals
    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                client, _ = self.lsock.accept()
            except OSError:
                return
            self.accepted += 1
            if self.refusing:
                self._rst(client)
                continue
            try:
                up = socket.create_connection((UP_HOST, UP_PORT), timeout=2)
            except OSError:
                client.close()
                continue
            c = _Conn(self.accepted, client, up)
            with self._lock:
                self.conns.append(c)
            for fn in (self._c2s, self._s2c):
                t = threading.Thread(target=fn, args=(c,), daemon=True)
                self._threads.append(t)
                t.start()

    @staticmethod
    def _rst(sock: socket.socket) -> None:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))   # close() sends RST
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass

    def _close(self, c: _Conn, rst: bool = False) -> None:
        if c.closed.is_set():
            return
        c.closed.set()
        for s, hard in ((c.client, rst), (c.upstream, False)):
            try:
                if hard:
                    self._rst(s)
                else:
                    s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass

    def _c2s(self, c: _Conn) -> None:
        buf = bytearray()
        try:
            while not c.closed.is_set():
                data = c.client.recv(65536)
                if not data:
                    break
                buf += data
                for cmd in parse_commands(buf):
                    with self._lock:
                        self.commands.append((c.id, cmd))
                        for r in list(self.rules):
                            if r[0](cmd):
                                self.rules.remove(r)
                                c.action = (r[1], r[2])
                                break
                c.upstream.sendall(data)
        except OSError:
            pass
        finally:
            if not c.silent:
                self._close(c)

    def _s2c(self, c: _Conn) -> None:
        try:
            while not c.closed.is_set():
                data = c.upstream.recv(65536)
                if not data:
                    break
                act, c.action = c.action, None
                if c.silent:
                    continue
                if act is None:
                    c.client.sendall(data)
                    continue
                kind, param = act
                if kind == "delay":
                    if c.closed.wait(param):
                        break
                    c.client.sendall(data)
                elif kind == "drop":                              # part of the reply, then a clean close
                    c.client.sendall(data[:max(1, len(data) // 2)])
                    break
                elif kind == "truncate":                          # part of the reply, then silence (conn stays open)
                    c.client.sendall(data[:max(1, len(data) // 2)])
                    c.silent = True
                elif kind == "blackhole":
                    c.silent = True
                elif kind == "reset":
                    self._close(c, rst=True)
                    return
        except OSError:
            pass
        finally:
            if not c.silent:
                self._close(c)


@pytest.fixture
def proxy():
    p = ChaosProxy()
    yield p
    p.close()


# =============================================================================================
# helpers
# =============================================================================================
@pytest.fixture(scope="module")
def prefix():
    return f"kelid:chaos:{uuid.uuid4().hex}:".encode()


@pytest.fixture(scope="module")
def raw(prefix):
    c = redis.Redis(host=UP_HOST, port=UP_PORT, db=DB, protocol=2, socket_timeout=10)
    yield c
    try:
        stale = list(c.scan_iter(match=prefix + b"*", count=1000))
        assert all(k.startswith(prefix) for k in stale)
        if stale:
            c.delete(*stale)
    finally:
        c.close()


@pytest.fixture
def big(raw, prefix):
    """A 300 KB string: its GETRANGE reply spans several TCP chunks, so cutting it is a genuine mid-reply drop."""
    k = prefix + b"big:" + uuid.uuid4().hex.encode()
    raw.set(k, bytes(i % 253 for i in range(300_000)))
    return k


class Sched:
    """Manual scheduler: the test fires the reconnect timer. jobs = [(ms, fn)]."""

    def __init__(self): self.jobs: list = []; self.lock = threading.Lock()

    def post_delayed(self, ms, fn):
        with self.lock:
            self.jobs.append((ms, fn))

    def fire(self) -> int:
        with self.lock:
            ms, fn = self.jobs.pop(0)
        fn()
        return ms

    def pending(self) -> int:
        with self.lock:
            return len(self.jobs)


def wait_for(cond, timeout=TIMEOUT, what="condition"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.005)
    raise AssertionError(f"timed out waiting for {what}")


def settle(s: Session) -> None:
    """The single worker is idle once a no-op submitted behind everything else has run."""
    s._pool.submit(lambda: None).result(TIMEOUT)


POLICY = BackoffPolicy(base_s=1.0, factor=2.0, cap_s=30.0, jitter=0.0, max_attempts=3, heartbeat_s=0)


def mk_session(proxy: ChaosProxy, policy: BackoffPolicy = POLICY, sched: Sched | None = None, resp: str = "2"):
    sched = sched or Sched()
    states: list = []
    s = Session(ConnectionProfile(name="chaos", host="127.0.0.1", port=proxy.port, db=DB, resp=resp,
                                  connect_timeout=2.0, command_timeout=CMD_TIMEOUT),
                lambda: None, scheduler=sched, policy=policy, rnd=lambda: 0.5)
    s.subscribe_state(states.append)
    return s, sched, states


@pytest.fixture
def made(proxy):
    sessions: list[Session] = []

    def make(**kw):
        s, sched, states = mk_session(proxy, **kw)
        sessions.append(s)
        s.connect().result(TIMEOUT)
        return s, sched, states

    yield make
    for s in sessions:
        s.close()


def sever(proxy: ChaosProxy) -> None:
    """Kill the live connections AND make every redial fail. (redis-py transparently redials an idle socket that the
    peer closed, before the command is even sent; refusing the redial is what turns that into a visible loss.)"""
    proxy.refuse(True)
    proxy.kill_all()


def is_getrange(key):
    return lambda c: c[0].upper() == b"GETRANGE" and c[1] == key


HANDSHAKE = {b"HELLO", b"PING", b"INFO", b"DBSIZE", b"SELECT", b"CLIENT", b"AUTH", b"CONFIG"}   # CONFIG GET databases only (the gate allows nothing else)


# =============================================================================================
# sanity: the proxy is transparent
# =============================================================================================
def test_through_a_pass_through_proxy_reads_are_exact(made, proxy, big, raw):
    s, sched, states = made()
    assert s.status.state is ConnState.CONNECTED and s.epoch == 1
    assert [x.state for x in states] == [ConnState.CONNECTING, ConnState.CONNECTED]
    want = raw.get(big)
    assert s.get_range(big, 0, len(want)).result(TIMEOUT) == want
    assert proxy.count(is_getrange(big)) == 1


# =============================================================================================
# the connection dies mid-reply, in every way a network can do it
# =============================================================================================
@pytest.mark.parametrize("action", ["drop", "reset", "truncate", "blackhole"])
def test_mid_reply_failure_is_a_clean_loss_and_never_replayed(made, proxy, big, action):
    s, sched, states = made()
    proxy.arm(is_getrange(big), action)
    t0 = time.monotonic()
    with pytest.raises(ConnectionLost):
        s.get_range(big, 0, 300_000).result(TIMEOUT)
    assert time.monotonic() - t0 < TIMEOUT - 3                      # failed (or timed out at 1 s), never hung
    st = s.status
    assert st.state is ConnState.RECONNECTING and st.attempt == 1 and st.retry_in == 1.0
    assert st.epoch == 1 and sched.pending() == 1                   # exactly one retry timer, not yet fired
    n_loss = proxy.mark()
    # while down, reads fail fast WITHOUT touching the network
    with pytest.raises(ConnectionLost):
        s.dbsize().result(TIMEOUT)
    assert proxy.mark() == n_loss and proxy.accepted == 1

    assert sched.fire() == 1000
    settle(s)
    wait_for(lambda: s.status.state is ConnState.CONNECTED, what="reconnected")
    assert s.epoch == 2 and s.status.attempt == 0
    after = proxy.names(n_loss)
    assert after and set(after) <= HANDSHAKE | {b"HELLO"}, after        # only handshake commands on the new connection
    assert proxy.count(is_getrange(big)) == 1                       # the failed command was NOT replayed
    assert s.dbsize().result(TIMEOUT) >= 0
    assert [x.state for x in states][-3:] == [ConnState.CONNECTED, ConnState.RECONNECTING, ConnState.CONNECTED]


def test_failure_on_a_small_reply_also_recovers(made, proxy, prefix, raw):
    k = prefix + b"small"
    raw.set(k, b"v")
    s, sched, _ = made()
    proxy.arm(lambda c: c[0].upper() == b"TYPE" and c[1] == k, "drop")
    with pytest.raises(ConnectionLost):
        s.open_value(k).result(TIMEOUT)
    sched.fire(); settle(s)
    wait_for(lambda: s.status.state is ConnState.CONNECTED)
    assert s.open_value(k).result(TIMEOUT).type == "string"
    assert proxy.count(lambda c: c[0].upper() == b"TYPE" and c[1] == k) == 2   # once failed, once by the user's new call


def test_delay_below_timeout_is_just_slow_not_a_loss(made, proxy, big, raw):
    s, sched, states = made()
    proxy.arm(is_getrange(big), "delay", 0.3)
    t0 = time.monotonic()
    assert s.get_range(big, 0, 1000).result(TIMEOUT) == raw.getrange(big, 0, 999)
    assert time.monotonic() - t0 >= 0.25
    assert s.status.state is ConnState.CONNECTED and s.epoch == 1 and sched.pending() == 0
    assert len(states) == 2


def test_delay_beyond_timeout_is_a_loss_and_the_late_reply_is_discarded(made, proxy, big):
    s, sched, _ = made()
    proxy.arm(is_getrange(big), "delay", 3.0)
    t0 = time.monotonic()
    with pytest.raises(ConnectionLost):
        s.get_range(big, 0, 1000).result(TIMEOUT)
    assert CMD_TIMEOUT * 0.8 <= time.monotonic() - t0 < 3.0           # timed out at the socket, did not wait for the reply
    assert s.status.state is ConnState.RECONNECTING
    sched.fire(); settle(s)
    wait_for(lambda: s.status.state is ConnState.CONNECTED)
    # the reply that arrives late belongs to the dead connection; the new one answers its own command
    assert s.dbsize().result(TIMEOUT) >= 0
    assert s.get_range(big, 0, 10).result(TIMEOUT) == bytes(range(10))
    assert proxy.count(is_getrange(big)) == 2


def test_first_connect_failure_is_failed_without_retry(proxy):
    proxy.refuse()
    s, sched, states = mk_session(proxy)
    try:
        with pytest.raises(Exception):
            s.connect().result(TIMEOUT)
        assert s.status.state is ConnState.FAILED and sched.pending() == 0
        assert [x.state for x in states] == [ConnState.CONNECTING, ConnState.FAILED]
    finally:
        s.close()


# =============================================================================================
# backoff, retry_now, stop
# =============================================================================================
def test_backoff_sequence_then_gives_up_then_manual_retry_recovers(made, proxy, big):
    s, sched, states = made()
    sever(proxy)                                                     # every redial is accepted-and-reset
    with pytest.raises(ConnectionLost):
        s.dbsize().result(TIMEOUT)                                   # the next read notices the dead socket
    assert s.status.state is ConnState.RECONNECTING and s.status.retry_in == 1.0
    delays = [s.status.retry_in]
    for expect_attempt in (2, 3):
        sched.fire(); settle(s)
        assert s.status.state is ConnState.RECONNECTING and s.status.attempt == expect_attempt
        delays.append(s.status.retry_in)
    assert delays == [1.0, 2.0, 4.0]                                 # base * factor^n, jitter 0
    sched.fire(); settle(s)                                          # attempt 3 fails: max_attempts reached
    st = s.status
    assert st.state is ConnState.FAILED and st.attempt == 3 and st.error and sched.pending() == 0
    accepted = proxy.accepted
    # nothing is dialled behind the user's back once FAILED
    time.sleep(0.2)
    assert proxy.accepted == accepted
    proxy.refuse(False)
    s.retry_now()
    wait_for(lambda: s.status.state is ConnState.CONNECTED, what="manual retry")
    assert s.epoch == 2 and s.dbsize().result(TIMEOUT) >= 0


def test_idle_socket_closed_by_peer_is_redialled_by_the_client_library_and_command_sent_once(made, proxy):
    """Characterisation: redis-py notices the half-closed idle socket before sending and redials transparently, so
    Kelid still sees CONNECTED (same epoch). The command itself is sent exactly once, on the fresh socket."""
    s, sched, _ = made()
    n = proxy.mark()
    proxy.kill_all()
    wait_for(lambda: all(c.closed.is_set() for c in proxy.conns), what="proxy closed the idle socket")
    assert s.dbsize().result(TIMEOUT) >= 0
    assert s.status.state is ConnState.CONNECTED and s.epoch == 1 and sched.pending() == 0
    assert proxy.names(n).count(b"DBSIZE") == 1


def test_retry_now_cancels_the_pending_timer(made, proxy):
    s, sched, _ = made()
    sever(proxy)
    with pytest.raises(ConnectionLost):
        s.dbsize().result(TIMEOUT)
    assert sched.pending() == 1
    proxy.refuse(False)
    before = proxy.accepted
    s.retry_now()
    wait_for(lambda: s.status.state is ConnState.CONNECTED)
    assert proxy.accepted == before + 1
    sched.fire(); settle(s)                                          # the old timer fires late: must be a no-op
    assert proxy.accepted == before + 1 and s.status.state is ConnState.CONNECTED and s.epoch == 2


def test_stop_reconnect_stops_dialling(made, proxy):
    s, sched, _ = made()
    sever(proxy)
    with pytest.raises(ConnectionLost):
        s.dbsize().result(TIMEOUT)
    s.stop_reconnect()
    assert s.status.state is ConnState.STOPPED
    before = proxy.accepted
    sched.fire(); settle(s)
    assert proxy.accepted == before and s.status.state is ConnState.STOPPED
    proxy.refuse(False)
    s.retry_now()                                                    # the user can still resume
    wait_for(lambda: s.status.state is ConnState.CONNECTED)


def test_heartbeat_notices_a_dead_socket_without_any_user_action(proxy):
    policy = BackoffPolicy(jitter=0.0, max_attempts=3, heartbeat_s=15.0)
    s, sched, states = mk_session(proxy, policy=policy)
    try:
        s.connect().result(TIMEOUT)
        assert sched.pending() == 1                                  # heartbeat armed (15 s, never really waited)
        ms, beat = sched.jobs[0]
        assert ms == 15000
        sever(proxy)
        sched.fire(); settle(s)                                      # the idle PING hits the dead socket
        wait_for(lambda: s.status.state is ConnState.RECONNECTING, what="loss noticed by heartbeat")
        assert states[-1].state is ConnState.RECONNECTING
    finally:
        s.close()


def test_close_does_not_hang_on_a_stalled_command(made, proxy, big):
    s, sched, _ = made()
    proxy.arm(is_getrange(big), "blackhole")
    fut = s.get_range(big, 0, 1000)
    wait_for(lambda: proxy.count(is_getrange(big)) == 1, what="command reached the proxy")
    t0 = time.monotonic()
    s.close()
    assert time.monotonic() - t0 < 1.0                               # close never waits for the worker
    with pytest.raises(RuntimeError):
        s.dbsize().result(TIMEOUT)
    with pytest.raises(Exception):                                   # the stalled call ends (timeout) instead of hanging
        fut.result(TIMEOUT)
    assert proxy.accepted == 1                                       # closing must not trigger a redial either


def test_closed_session_does_not_reconnect_after_a_late_failure(made, proxy, big):
    s, sched, _ = made()
    proxy.arm(is_getrange(big), "truncate")
    fut = s.get_range(big, 0, 300_000)
    wait_for(lambda: proxy.count(is_getrange(big)) == 1)
    s.close()
    with pytest.raises(Exception):
        fut.result(TIMEOUT)
    accepted = proxy.accepted
    while sched.pending():
        sched.fire()
    time.sleep(0.1)
    assert proxy.accepted == accepted                                # a closed session never dials again


def test_stale_epoch_loss_report_is_ignored(made, proxy, big):
    s, sched, _ = made()
    proxy.arm(is_getrange(big), "drop")
    with pytest.raises(ConnectionLost):
        s.get_range(big, 0, 300_000).result(TIMEOUT)
    sched.fire(); settle(s)
    wait_for(lambda: s.status.state is ConnState.CONNECTED)
    assert s.epoch == 2
    s._pool.submit(s._on_loss, ConnectionError("late failure of the OLD connection"), 1).result(TIMEOUT)
    assert s.status.state is ConnState.CONNECTED and s.epoch == 2 and sched.pending() == 0
    assert s.dbsize().result(TIMEOUT) >= 0


def test_server_error_is_not_a_connection_loss(made, proxy, prefix, raw):
    k = prefix + b"wrongtype"
    raw.set(k, b"x")
    s, sched, _ = made()
    with pytest.raises(redis.exceptions.ResponseError):             # WRONGTYPE: a server answer, not a dead socket
        s.read_page(k, "hash", 0).result(TIMEOUT)
    assert s.status.state is ConnState.CONNECTED and s.epoch == 1 and sched.pending() == 0


# =============================================================================================
# generation counters: stale results never reach the UI
# =============================================================================================
def immediate(fut, cb):
    fut.add_done_callback(lambda f: cb(f.exception() or f.result()))


class Panel:
    def __init__(self): self.calls: list = []; self._l = threading.Lock()

    def __getattr__(self, n):
        def f(*a):
            with self._l:
                self.calls.append((n, a))
        return f

    def all(self, name):
        with self._l:
            return [a for c, a in self.calls if c == name]


def test_value_panel_drops_a_slow_stale_result_when_another_key_is_opened(made, proxy, prefix, raw):
    ka, kb = prefix + b"stale:A", prefix + b"stale:B"
    raw.set(ka, b"AAAA")
    raw.set(kb, b"BBBB")
    s, sched, _ = made()
    v = Panel()
    p = ValuePanelPresenter(v, s, immediate)
    proxy.arm(lambda c: c[0].upper() == b"TYPE" and c[1] == ka, "delay", 0.5)   # A's very first reply is slow
    p.open(ka)
    wait_for(lambda: proxy.count(lambda c: c[0].upper() == b"TYPE" and c[1] == ka) == 1, what="A in flight")
    p.open(kb)                                                       # selection moves on while A is still in flight
    wait_for(lambda: v.all("show_text"), what="B shown")
    settle(s)                                                        # A's result has certainly arrived by now
    assert [a[0] for a in v.all("show_text")] == ["BBBB"]
    assert all(h[0] == kb.decode() for h in v.all("show_header"))    # A never painted a header
    assert proxy.count(lambda c: c[0].upper() == b"GETRANGE" and c[1] == ka) == 0   # and never fetched its body


def test_value_panel_ignores_results_of_a_closed_presenter(made, proxy, prefix, raw):
    k = prefix + b"closed"
    raw.set(k, b"zzz")
    s, sched, _ = made()
    v = Panel()
    p = ValuePanelPresenter(v, s, immediate)
    proxy.arm(lambda c: c[0].upper() == b"TYPE" and c[1] == k, "delay", 0.3)
    p.open(k)
    wait_for(lambda: proxy.count(lambda c: c[0].upper() == b"TYPE" and c[1] == k) == 1)
    p.close()
    settle(s)
    assert not v.all("show_text") and not v.all("show_header")


class FakeBrowser:
    def __init__(self):
        self.calls: list = []; self._l = threading.Lock(); self.keys: list = []

    def __getattr__(self, n):
        def f(*a):
            with self._l:
                self.calls.append((n, a))
                if n == "add_keys":
                    self.keys += a[0]
                if n == "reset_keys":
                    self.keys.clear()
            if n in ("finish_keys", "apply_view"):
                return True
            if n == "type_counts":
                return {}
            if n == "shown_count":
                return len(self.keys)
        return f

    def all(self, name):
        with self._l:
            return [a for c, a in self.calls if c == name]


def test_browser_scan_interrupted_by_a_reset_shows_no_error_and_rescans_after_reconnect(made, proxy):
    s, sched, _ = made()
    view = FakeBrowser()
    vp = ValuePanelPresenter(Panel(), s, immediate)
    # on_opened() reconnects the already-connected session: that is a plain connect, no retries involved
    p = BrowserPresenter(view, s, immediate, s.profile, None, vp)
    proxy.arm(lambda c: c[0].upper() == b"SCAN", "reset")           # the first scan page dies by RST
    p.on_opened()
    wait_for(lambda: s.status.state is ConnState.RECONNECTING, what="scan loss noticed")
    settle(s)
    wait_for(lambda: any("scan interrupted" in a[3] for a in view.all("show_progress")), what="interrupted note")
    assert not view.all("show_scan_error")                           # the stale ConnectionLost must not surface as an error
    assert view.all("set_stale") and view.all("set_stale")[-1][0] is True
    scans_before = proxy.count(lambda c: c[0].upper() == b"SCAN")
    assert scans_before == 1

    sched.fire(); settle(s)
    wait_for(lambda: s.status.state is ConnState.CONNECTED, what="reconnected")
    wait_for(lambda: view.all("finish_keys"), what="rescan finished")
    settle(s)
    assert view.all("set_stale")[-1][0] is False
    assert any("Reconnected" in a[0] for a in view.all("set_reconnect_banner"))
    assert proxy.count(lambda c: c[0].upper() == b"SCAN") == 2      # one fresh scan; the failed one was not retried blindly
    assert not view.all("show_scan_error")
    p.on_closed()
