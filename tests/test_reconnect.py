import threading

import pytest
import redis

from kelid.domain.profile import ConnectionProfile
from kelid.services.reconnect import (BackoffPolicy, ConnectionLost, ConnState, is_connection_loss, is_fatal)
from kelid.services.session import Session


# ---- policy and classifiers ---------------------------------------------------------------
def test_backoff_grows_caps_and_jitters():
    p = BackoffPolicy(jitter=0.0)
    assert [p.delay(n) for n in (1, 2, 3, 4, 5, 6, 7, 20)] == [1, 2, 4, 8, 16, 30, 30, 30]
    j = BackoffPolicy(jitter=0.25)
    assert j.delay(3, lambda: 0.0) == 3.0 and j.delay(3, lambda: 1.0) == 5.0 and j.delay(3, lambda: 0.5) == 4.0


def test_loss_vs_server_error_vs_fatal():
    R = redis.exceptions
    for e in (R.ConnectionError("x"), R.TimeoutError("x"), ConnectionResetError(), TimeoutError(), OSError("x"),
              R.ResponseError("LOADING Redis is loading"), R.ResponseError("MASTERDOWN x"), ConnectionLost()):
        assert is_connection_loss(e), e
    for e in (R.ResponseError("WRONGTYPE Operation"), R.ResponseError("NOPERM no"), ValueError("x"),
              R.ResponseError("ERR unknown command")):
        assert not is_connection_loss(e), e
    for e in (R.AuthenticationError("bad"), R.ResponseError("WRONGPASS invalid username-password pair"),
              R.ResponseError("NOAUTH Authentication required.")):
        assert is_fatal(e), e
    assert not is_fatal(R.ConnectionError("Error 111 connecting"))


# ---- session state machine with a fake client, opener and scheduler -------------------------
class Sched:
    def __init__(self): self.jobs = []
    def post_delayed(self, ms, fn): self.jobs.append((ms, fn))
    def fire(self):
        ms, fn = self.jobs.pop(0); fn(); return ms


class Client:
    def __init__(self, owner): self.owner = owner; self.closed = False; self.drop = False
    def execute_command(self, *a):
        if self.drop:
            raise redis.exceptions.ConnectionError("Connection closed by server.")
        if a[0] == "DBSIZE": return 4
        if a[0] == "INFO": return {"db0": {"keys": 4}}
        if a[0] == "GETRANGE": return b"abc"
        if a[0] == "HLEN": return 1
        raise AssertionError(a)
    def pipeline(self, transaction=False): raise AssertionError
    def close(self): self.closed = True


class World:
    """Opener whose behaviour the test scripts: a list of outcomes (exception or 'ok') per attempt."""
    def __init__(self, outcomes): self.outcomes = list(outcomes); self.clients = []; self.passwords = 0
    def opener(self, p, pw, log=None):
        o = self.outcomes.pop(0) if self.outcomes else "ok"
        if o != "ok": raise o
        c = Client(self); self.clients.append(c); return c, 3, "Redis", "7.0"


def mk(outcomes=(), policy=None, password_calls=None):
    w, sc, states = World([]), Sched(), []
    def pw(): 
        if password_calls is not None: password_calls.append(1)
        return None
    s = Session(ConnectionProfile(name="t"), pw, opener=w.opener, scheduler=sc,
                policy=policy or BackoffPolicy(jitter=0.0, max_attempts=3, heartbeat_s=0), rnd=lambda: 0.5)
    s.subscribe_state(lambda st: states.append(st))
    s.connect().result(5)
    w.outcomes = list(outcomes)                 # scripted results for the reconnect attempts
    return s, w, sc, states


def settle(s):
    s._pool.submit(lambda: None).result(5)       # the single worker is idle after this returns


def test_first_connect_failure_does_not_auto_retry():
    w, sc = World([redis.exceptions.ConnectionError("refused")]), Sched()
    s = Session(ConnectionProfile(name="t"), lambda: None, opener=w.opener, scheduler=sc)
    with pytest.raises(redis.exceptions.ConnectionError):
        s.connect().result(5)
    assert s.status.state is ConnState.FAILED and not sc.jobs


def test_server_error_keeps_connected_and_loss_starts_reconnect():
    s, w, sc, states = mk()
    assert s.status.state is ConnState.CONNECTED and s.epoch == 1
    with pytest.raises(ValueError):
        s._submit(lambda: (_ for _ in ()).throw(ValueError("x"))).result(5)
    assert s.status.state is ConnState.CONNECTED
    w.clients[-1].drop = True
    with pytest.raises(ConnectionLost):
        s.dbsize().result(5)
    st = s.status
    assert st.state is ConnState.RECONNECTING and st.attempt == 1 and st.retry_in == 1.0
    assert w.clients[0].closed and len(sc.jobs) == 1
    with pytest.raises(ConnectionLost):                        # fail fast, no touch of the socket
        s.dbsize().result(5)
    s.close()


def test_attempts_follow_backoff_then_recover_and_epoch_bumps():
    s, w, sc, states = mk([redis.exceptions.ConnectionError("down"), redis.exceptions.TimeoutError("slow")])
    w.clients[-1].drop = True
    with pytest.raises(ConnectionLost): s.dbsize().result(5)
    assert sc.fire() == 1000; settle(s); assert s.status.attempt == 2 and s.status.retry_in == 2.0
    assert sc.fire() == 2000; settle(s); assert s.status.attempt == 3 and s.status.retry_in == 4.0
    assert sc.fire() == 4000; settle(s)                          # third outcome is "ok"
    assert s.status.state is ConnState.CONNECTED and s.epoch == 2 and s.status.attempt == 0
    assert s.dbsize().result(5) == 4
    assert [x.state for x in states][-1] is ConnState.CONNECTED
    s.close()


def test_gives_up_after_max_attempts_and_fatal_fails_at_once():
    err = redis.exceptions.ConnectionError("down")
    s, w, sc, _ = mk([err, err, err, err], BackoffPolicy(jitter=0.0, max_attempts=3, heartbeat_s=0))
    w.clients[-1].drop = True
    with pytest.raises(ConnectionLost): s.dbsize().result(5)
    for _ in range(3):
        sc.fire(); settle(s)
    assert s.status.state is ConnState.FAILED and "down" in s.status.error and not sc.jobs
    s2, w2, sc2, _ = mk([redis.exceptions.AuthenticationError("WRONGPASS")])
    w2.clients[-1].drop = True
    with pytest.raises(ConnectionLost): s2.dbsize().result(5)
    sc2.fire(); settle(s2)
    assert s2.status.state is ConnState.FAILED and s2.status.attempt == 1 and not sc2.jobs
    s.close(); s2.close()


def test_password_is_read_on_every_attempt():
    calls = []
    s, w, sc, _ = mk([redis.exceptions.ConnectionError("down")], password_calls=calls)
    n = len(calls); w.clients[-1].drop = True
    with pytest.raises(ConnectionLost): s.dbsize().result(5)
    sc.fire(); settle(s); sc.fire(); settle(s)
    assert len(calls) == n + 2
    s.close()


def test_retry_now_stop_and_stale_timer():
    s, w, sc, _ = mk([redis.exceptions.ConnectionError("down")] * 5, BackoffPolicy(jitter=0.0, max_attempts=0, heartbeat_s=0))
    w.clients[-1].drop = True
    with pytest.raises(ConnectionLost): s.dbsize().result(5)
    s.retry_now(); settle(s)                                     # dials at once, fails, plans attempt 2
    assert s.status.state is ConnState.RECONNECTING and s.status.attempt == 2
    s.stop_reconnect()
    assert s.status.state is ConnState.STOPPED
    for _ in range(len(sc.jobs)): sc.fire()                      # stale timers do nothing
    settle(s); assert s.status.state is ConnState.STOPPED
    s.retry_now(); settle(s)
    assert s.status.state in (ConnState.RECONNECTING, ConnState.CONNECTED)
    s.close()


def test_late_loss_from_an_old_epoch_is_ignored():
    s, w, sc, _ = mk()
    old = s.epoch
    s._submit_raw(s._on_loss, ConnectionError("late"), old - 1).result(5)
    assert s.status.state is ConnState.CONNECTED


def test_close_cancels_timer_and_closes_client_without_leaks():
    before = threading.active_count()
    s, w, sc, _ = mk()
    w.clients[-1].drop = True
    with pytest.raises(ConnectionLost): s.dbsize().result(5)
    s.close(); sc.fire(); settle_closed = None
    assert all(c.closed for c in w.clients)
    assert s.status.state is ConnState.RECONNECTING          # no attempt ran after close
    import time; time.sleep(0.2)
    assert threading.active_count() <= before + 1


def test_without_scheduler_a_loss_stops_instead_of_retrying():
    w = World([]); s = Session(ConnectionProfile(name="t"), lambda: None, opener=w.opener)
    s.connect().result(5); w.clients[-1].drop = True
    with pytest.raises(ConnectionLost): s.dbsize().result(5)
    assert s.status.state is ConnState.STOPPED
    s.retry_now(); settle(s); assert s.status.state is ConnState.CONNECTED
    s.close()


def test_failed_switch_db_restores_the_old_database():
    class C2(Client):
        pass
    w = World([]); s = Session(ConnectionProfile(name="t", db=0), lambda: None, opener=w.opener)
    s.connect().result(5)
    w.outcomes = [redis.exceptions.ResponseError("ERR DB index is out of range"), "ok"]
    with pytest.raises(redis.exceptions.ResponseError):
        s.switch_db(99).result(5)
    assert s.profile.db == 0 and s._client is not None and s.status.state is ConnState.CONNECTED
    s.close()


def test_heartbeat_detects_an_idle_dead_socket_and_stops_after_close():
    w, sc = World([]), Sched()
    s = Session(ConnectionProfile(name="t"), lambda: None, opener=w.opener, scheduler=sc,
                policy=BackoffPolicy(jitter=0.0, heartbeat_s=15), rnd=lambda: 0.5)
    s.connect().result(5)
    assert [ms for ms, _ in sc.jobs] == [15000]
    w.clients[-1].ping_ok = True
    orig = w.clients[-1].execute_command
    w.clients[-1].execute_command = lambda *a: b"PONG" if a[0] == "PING" and not w.clients[-1].drop else orig(*a)
    sc.fire(); settle(s)                                         # healthy beat: stays connected, chain continues
    assert s.status.state is ConnState.CONNECTED and [ms for ms, _ in sc.jobs] == [15000]
    w.clients[-1].drop = True
    sc.fire(); settle(s)                                         # the beat finds the dead socket
    assert s.status.state is ConnState.RECONNECTING
    sc.jobs.clear(); s.close()
