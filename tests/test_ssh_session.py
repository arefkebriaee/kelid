"""Slice 4 of the SSH tunnel (ADR-0028): Session, Test connection and the client factory use the tunnel.
Runs against the throwaway Redis on port 6391 (read-only commands only) through an in-process SSH server."""
import socket
import threading
import time

import pytest

pytest.importorskip("asyncssh")

from kelid.domain.profile import ConnectionProfile
from kelid.domain.ssh import SshHop
from kelid.services.client_factory import make_client
from kelid.services.connection_tester import test_connection as run_test_connection
from kelid.services.console_session import ConsoleSession
from kelid.services.command_log import CommandLog
from kelid.services.reconnect import ConnState
from kelid.services.session import Session
from ssh_test_server import SshTestServer

REDIS_PORT = 6391


def _redis_up() -> bool:
    try:
        socket.create_connection(("127.0.0.1", REDIS_PORT), timeout=1).close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _redis_up(), reason="the throwaway Redis on port 6391 is not running")


@pytest.fixture
def ssh():
    s = SshTestServer().start()
    yield s
    try:
        s.stop()
    except Exception:
        pass


def _profile(ssh, **kw):
    # host/port are the Redis server as the SSH server sees it
    return ConnectionProfile(name="tun", host="127.0.0.1", port=REDIS_PORT, connect_timeout=5,
                             ssh=[SshHop(host="127.0.0.1", port=ssh.port, user=ssh.user, auth="password", has_secret=True)], **kw)


def _kw(ssh, password=None, verifier=lambda info: True):
    return dict(ssh_password_provider=lambda i: password if password is not None else ssh.password, host_key_verifier=verifier)


def _tunnel_threads() -> int:
    return sum(1 for t in threading.enumerate() if t.name == "kelid-ssh-tunnel")


class Sched:
    def __init__(self):
        self.jobs = []

    def post_delayed(self, ms, fn):
        self.jobs.append((ms, fn))


def _wait(cond, secs=10):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_a_session_connects_through_the_tunnel_and_closes_it(ssh):
    before = _tunnel_threads()
    s = Session(_profile(ssh), lambda: None, **_kw(ssh))
    info = s.connect().result(20)
    try:
        assert info.product in ("Redis", "Valkey")
        assert s.dbsize().result(10) >= 0
        assert ssh.forward_requests == [("127.0.0.1", REDIS_PORT)]
        assert _tunnel_threads() == before + 1
    finally:
        s.close()
    assert _wait(lambda: _tunnel_threads() == before)


def test_a_profile_without_a_tunnel_does_not_touch_ssh(ssh):
    p = ConnectionProfile(name="direct", host="127.0.0.1", port=REDIS_PORT, connect_timeout=5)
    s = Session(p, lambda: None, **_kw(ssh))
    try:
        s.connect().result(20)
        assert ssh.forward_requests == [] and _tunnel_threads() == 0
    finally:
        s.close()


def test_a_wrong_ssh_password_fails_at_once_and_is_not_retried(ssh):
    sched = Sched()
    s = Session(_profile(ssh), lambda: None, scheduler=sched, **_kw(ssh, password="s3cr3t-bad-pw"))
    try:
        with pytest.raises(Exception) as err:
            s.connect().result(20)
        assert "s3cr3t-bad-pw" not in str(err.value)
        assert s.status.state is ConnState.FAILED
        assert sched.jobs == []                       # fatal: no retry was planned
        assert len(ssh.login_attempts) == 1
        assert _wait(lambda: _tunnel_threads() == 0)
    finally:
        s.close()


def test_a_refused_host_key_sends_no_password_and_fails(ssh):
    s = Session(_profile(ssh), lambda: None, **_kw(ssh, verifier=lambda info: False))
    try:
        with pytest.raises(Exception):
            s.connect().result(20)
        assert ssh.login_attempts == [] and s.status.state is ConnState.FAILED
    finally:
        s.close()


def test_no_verifier_means_a_tunnelled_session_cannot_connect(ssh):
    s = Session(_profile(ssh), lambda: None, ssh_password_provider=lambda i: ssh.password)
    try:
        with pytest.raises(Exception):
            s.connect().result(20)
        assert ssh.login_attempts == []
    finally:
        s.close()


def test_a_dropped_tunnel_starts_a_reconnect_that_opens_a_new_one(ssh):
    sched = Sched()
    s = Session(_profile(ssh), lambda: None, scheduler=sched, **_kw(ssh))
    try:
        s.connect().result(20)
        assert s.epoch == 1
        ssh.drop_connections(close_listener=False)
        assert _wait(lambda: s.status.state is ConnState.RECONNECTING), s.status
        assert _wait(lambda: any(True for _ in sched.jobs))
        while sched.jobs:                                   # run the planned retries (the heartbeat chain has none yet)
            ms, fn = sched.jobs.pop(0)
            fn()
            if _wait(lambda: s.status.state is ConnState.CONNECTED, 5):
                break
        assert s.status.state is ConnState.CONNECTED and s.epoch == 2
        assert s.dbsize().result(10) >= 0
    finally:
        s.close()
    assert _wait(lambda: _tunnel_threads() == 0)


def test_test_connection_goes_through_the_tunnel_and_cleans_up(ssh):
    r = run_test_connection(_profile(ssh), None, **_kw(ssh))
    assert r.ok and "SSH tunnel" in r.summary, r
    assert ssh.forward_requests == [("127.0.0.1", REDIS_PORT)]
    assert _wait(lambda: _tunnel_threads() == 0)


def test_test_connection_names_an_ssh_failure_as_ssh(ssh):
    r = run_test_connection(_profile(ssh), None, **_kw(ssh, password="nope"))
    assert not r.ok and r.summary.lower().startswith("ssh authentication failed"), r.summary
    assert "nope" not in r.summary + r.detail
    assert _tunnel_threads() == 0


def test_the_console_without_a_tunnel_refuses_instead_of_going_around_it(ssh):
    c = ConsoleSession(_profile(ssh), lambda: None, CommandLog())
    try:
        assert "tunnel is not open" in c._ensure()
        assert c._client is None and ssh.forward_requests == []
    finally:
        c.close()


def test_the_console_shares_the_sessions_tunnel(ssh):
    s = Session(_profile(ssh), lambda: None, **_kw(ssh))
    s.connect().result(15)
    c = ConsoleSession(_profile(ssh), lambda: None, CommandLog(), endpoint_provider=s.tunnel_endpoint)
    try:
        assert c.run([b"PING"]).result(15).reply in (b"PONG", "PONG", True)
        assert len(ssh.forward_requests) >= 2            # browser connection and console connection, ONE ssh login
        assert len(ssh.login_attempts) == 1
        assert _tunnel_threads() == 1
    finally:
        c.close()
        s.close()
    assert _wait(lambda: _tunnel_threads() == 0)


def test_closing_the_session_ends_the_consoles_path_too(ssh):
    s = Session(_profile(ssh), lambda: None, **_kw(ssh))
    s.connect().result(15)
    c = ConsoleSession(_profile(ssh), lambda: None, CommandLog(), endpoint_provider=s.tunnel_endpoint)
    try:
        assert c.run([b"PING"]).result(15).kind == "reply"
        s.close()
        assert _wait(lambda: s.tunnel_endpoint() is None)
        c._drop()
        r = c.run([b"PING"]).result(15)
        assert r.kind == "notsent" or "tunnel is not open" in r.text
    finally:
        c.close()


def test_tls_through_a_tunnel_is_checked_against_the_redis_host_not_127_0_0_1():
    p = ConnectionProfile(name="t", host="redis.internal", port=6380, tls=True)
    c = make_client(p, None, 2, endpoint=("127.0.0.1", 45678))
    kw = c.connection_pool.connection_kwargs
    assert (kw["host"], kw["port"]) == ("127.0.0.1", 45678)
    inst = c.connection_pool.connection_class(**kw)
    seen = []
    import redis
    orig = redis.SSLConnection._wrap_socket_with_ssl
    redis.SSLConnection._wrap_socket_with_ssl = lambda self, sock: seen.append(self.host) or sock
    try:
        inst._wrap_socket_with_ssl(object())
    finally:
        redis.SSLConnection._wrap_socket_with_ssl = orig
    assert seen == ["redis.internal"]


def test_an_explicit_tls_server_name_still_wins_through_a_tunnel():
    p = ConnectionProfile(name="t", host="redis.internal", port=6380, tls=True, tls_server_name="cert.example")
    c = make_client(p, None, 2, endpoint=("127.0.0.1", 45678))
    inst = c.connection_pool.connection_class(**c.connection_pool.connection_kwargs)
    import redis
    seen = []
    orig = redis.SSLConnection._wrap_socket_with_ssl
    redis.SSLConnection._wrap_socket_with_ssl = lambda self, sock: seen.append(self.host) or sock
    try:
        inst._wrap_socket_with_ssl(object())
    finally:
        redis.SSLConnection._wrap_socket_with_ssl = orig
    assert seen == ["cert.example"]
