"""Slice 2 of the SSH tunnel (ADR-0028): one hop, password auth, against an in-process SSH server."""
import os
import socket
import threading
import time

import pytest

pytest.importorskip("asyncssh")

from kelid.domain.ssh import SshHop
from kelid.services.ssh_tunnel import (HostKeyInfo, SshAuthFailed, SshHostKeyRejected, SshTunnel, SshUnreachable,
                                       open_tunnel)
from ssh_test_server import EchoServer, SshTestServer, echo_roundtrip


@pytest.fixture
def echo():
    e = EchoServer()
    yield e
    e.stop()


@pytest.fixture
def ssh():
    s = SshTestServer().start()
    yield s
    try:
        s.stop()
    except Exception:
        pass


def _hop(ssh, **kw):
    return SshHop(host="127.0.0.1", port=ssh.port, user=kw.pop("user", ssh.user), auth="password", has_secret=True)


def _trust(seen):
    def verifier(info: HostKeyInfo) -> bool:
        seen.append(info)
        return True
    return verifier


def _fds() -> int:
    return len(os.listdir("/proc/self/fd"))


def _tunnel_threads() -> int:
    return sum(1 for t in threading.enumerate() if t.name == "kelid-ssh-tunnel")


def _listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def test_a_tunnel_forwards_to_the_target(ssh, echo):
    seen: list[HostKeyInfo] = []
    t = open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password, verifier=_trust(seen))
    try:
        assert t.host == "127.0.0.1" and t.port > 0 and t.alive
        assert echo_roundtrip(t.port, b"PING\r\n") == b"PING\r\n"
        assert ssh.forward_requests == [("127.0.0.1", echo.port)]
        assert len(seen) == 1 and seen[0].fingerprint == ssh.fingerprint and seen[0].key_type == "ssh-ed25519"
    finally:
        t.close()


def test_the_host_key_is_checked_before_any_password_is_sent(ssh, echo):
    seen: list[HostKeyInfo] = []

    def refuse(info):
        seen.append(info)
        return False
    with pytest.raises(SshHostKeyRejected):
        open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password, verifier=refuse)
    assert len(seen) == 1
    assert ssh.login_attempts == []            # the server never saw a password


def test_no_verifier_means_every_host_key_is_refused(ssh, echo):
    with pytest.raises(SshHostKeyRejected):
        open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password)
    assert ssh.login_attempts == []


def test_a_wrong_password_is_an_auth_failure_without_the_password_in_the_message(ssh, echo):
    with pytest.raises(SshAuthFailed) as err:
        open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: "hunter2-wrong", verifier=_trust([]))
    assert "hunter2-wrong" not in str(err.value) and ssh.password not in str(err.value)


def test_a_missing_password_is_an_auth_failure_and_connects_nowhere(ssh, echo):
    with pytest.raises(SshAuthFailed):
        open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: None, verifier=_trust([]))
    assert ssh.login_attempts == []


def test_an_unreachable_ssh_server_is_classified(echo):
    s = SshTestServer().start()
    port = s.port
    s.stop()
    hop = SshHop(host="127.0.0.1", port=port, user="u", auth="password")
    with pytest.raises(SshUnreachable):
        open_tunnel([hop], "127.0.0.1", echo.port, password_for=lambda i: "x", verifier=_trust([]), connect_timeout=3)


def test_only_one_password_hop_is_supported_for_now(ssh, echo):
    with pytest.raises(ValueError):
        open_tunnel([_hop(ssh), _hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: "x", verifier=_trust([]))
    with pytest.raises(ValueError):
        open_tunnel([SshHop(host="h", user="u", auth="agent")], "127.0.0.1", 1, verifier=_trust([]))


def test_close_releases_every_thread_socket_and_descriptor(ssh, echo):
    baseline_fds, baseline_threads = _fds(), _tunnel_threads()
    t = open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password, verifier=_trust([]))
    port = t.port
    assert echo_roundtrip(port) == b"PING\r\n" and _listening(port)
    t.close()
    t.close()                                           # idempotent
    assert not t.alive and not _listening(port)
    assert _tunnel_threads() == baseline_threads
    time.sleep(0.2)
    assert _fds() <= baseline_fds + 1                   # sockets of the in-process server may linger a moment


def test_repeated_open_close_does_not_leak(ssh, echo):
    t = open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password, verifier=_trust([]))
    t.close()
    time.sleep(0.2)
    baseline_fds, baseline_threads = _fds(), _tunnel_threads()
    for _ in range(5):
        t = open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password, verifier=_trust([]))
        echo_roundtrip(t.port)
        t.close()
    with pytest.raises(SshAuthFailed):
        open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: "bad", verifier=_trust([]))
    time.sleep(0.3)
    assert _tunnel_threads() == baseline_threads
    assert _fds() <= baseline_fds + 2


def test_the_listener_is_loopback_only(ssh, echo):
    t = open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password, verifier=_trust([]))
    try:
        with open("/proc/net/tcp") as fh:
            rows = [line.split() for line in fh.readlines()[1:]]
        mine = [r for r in rows if r[1].endswith(f":{t.port:04X}") and r[3] == "0A"]     # state 0A = LISTEN
        assert mine and all(r[1].startswith("0100007F") for r in mine)               # 127.0.0.1 only
    finally:
        t.close()


def test_a_lost_connection_calls_back_and_is_not_alive(ssh, echo):
    t = open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password, verifier=_trust([]))
    fired = threading.Event()
    t.on_closed(fired.set)
    ssh.drop_connections()
    assert fired.wait(10)
    assert not t.alive
    t.close()


def test_close_does_not_call_the_loss_callback(ssh, echo):
    t = open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password, verifier=_trust([]))
    fired = threading.Event()
    t.on_closed(fired.set)
    t.close()
    assert not fired.wait(0.5)
