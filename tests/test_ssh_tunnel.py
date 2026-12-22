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


def _settles(cond, secs: float = 5.0) -> bool:
    """Descriptors of the in-process test server and of closing sockets are released a moment after close(): wait for it."""
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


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


def test_only_one_hop_and_known_auth_methods_are_supported_for_now(ssh, echo):
    with pytest.raises(ValueError):
        open_tunnel([_hop(ssh), _hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: "x", verifier=_trust([]))
    with pytest.raises(ValueError):
        open_tunnel([SshHop(host="h", user="u", auth="magic")], "127.0.0.1", 1, verifier=_trust([]))


def test_close_releases_every_thread_socket_and_descriptor(ssh, echo):
    assert _settles(lambda: _tunnel_threads() == 0)              # threads of earlier tests have ended
    baseline_fds, baseline_threads = _fds(), _tunnel_threads()
    t = open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password, verifier=_trust([]))
    port = t.port
    assert echo_roundtrip(port) == b"PING\r\n" and _listening(port)
    t.close()
    t.close()                                           # idempotent
    assert not t.alive and not _listening(port)
    assert _settles(lambda: _tunnel_threads() == baseline_threads)
    assert _settles(lambda: _fds() <= baseline_fds + 1)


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
    assert _settles(lambda: _tunnel_threads() == baseline_threads)
    assert _settles(lambda: _fds() <= baseline_fds + 2)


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


# ---- slice 3: error classes and reconnect rules (ADR-0028 points 11 and 12) ----
from kelid.services.connection_tester import classify_error
from kelid.services.reconnect import is_connection_loss, is_fatal
from kelid.services import ssh_errors as E

FATAL = [E.SshAuthFailed, E.SshPassphraseWrong, E.SshAgentUnavailable, E.SshHostKeyRejected, E.SshHostKeyChanged]
RETRY = [E.SshUnreachable, E.SshTunnelDropped, E.SshForwardRefused]


@pytest.mark.parametrize("cls", FATAL)
def test_login_and_host_key_failures_are_fatal_and_never_retried(cls):
    exc = cls("x")
    assert is_fatal(exc) and not is_connection_loss(exc)


@pytest.mark.parametrize("cls", RETRY)
def test_unreachable_dropped_and_refused_forwarding_are_retried(cls):
    exc = cls("x")
    assert not is_fatal(exc) and is_connection_loss(exc)


def test_every_class_has_its_own_label_and_names_ssh():
    labels = [c.label for c in FATAL + RETRY]
    assert len(set(labels)) == len(labels)
    assert all("ssh" in l.lower() for l in labels)


def test_the_classifier_names_ssh_failures_before_redis_or_socket_ones():
    # the text mentions things the Redis classifier would grab ("authentication", "connection refused", "timed out")
    for cls, text in [(E.SshAuthFailed, "authentication failed: connection refused"), (E.SshUnreachable, "timed out")]:
        label, message = classify_error(cls(text))
        assert label == cls.label and text in message


def test_a_wrapped_ssh_error_is_still_found():
    try:
        try:
            raise E.SshHostKeyChanged("The host key of b:22 changed.")
        except E.SshError as inner:
            raise RuntimeError("could not connect") from inner
    except RuntimeError as outer:
        assert classify_error(outer)[0] == "SSH host key changed"


def test_redis_errors_are_classified_as_before():
    assert classify_error(ConnectionRefusedError("[Errno 111] Connection refused"))[0] == "connection refused"
    assert classify_error(TimeoutError("timed out"))[0] == "timeout"


def test_the_tunnel_module_still_exports_its_errors():
    from kelid.services import ssh_tunnel
    assert ssh_tunnel.SshAuthFailed is E.SshAuthFailed and ssh_tunnel.SshError is E.SshError


def test_close_works_while_a_client_socket_is_still_open(ssh, echo):
    # a Redis client that has not closed its socket must not make the tunnel hang on close (asyncio waits for open sockets)
    t = open_tunnel([_hop(ssh)], "127.0.0.1", echo.port, password_for=lambda i: ssh.password, verifier=_trust([]))
    c = socket.create_connection(("127.0.0.1", t.port))
    c.sendall(b"x")
    c.recv(10)
    started = time.time()
    t.close()
    c.close()
    assert time.time() - started < 5
    assert not _listening(t.port)
