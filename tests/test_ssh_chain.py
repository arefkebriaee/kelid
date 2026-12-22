"""Slice 9 of the SSH tunnel (ADR-0028): a jump chain. Hop 0 is reached directly, hop i through hop i-1."""
import threading
import time

import pytest

pytest.importorskip("asyncssh")
import asyncssh

from kelid.domain.ssh import MAX_HOPS, SshHop
from kelid.services.ssh_errors import SshAuthFailed, SshForwardRefused, SshHostKeyChanged, SshHostKeyRejected
from kelid.services.ssh_tunnel import open_tunnel
from ssh_test_server import EchoServer, SshTestServer, echo_roundtrip


@pytest.fixture
def echo():
    e = EchoServer()
    yield e
    e.stop()


@pytest.fixture
def chain():
    a = SshTestServer(user="jump", password="pw-of-the-bastion").start()
    b = SshTestServer(user="inner", password="pw-of-the-inner").start()
    yield a, b
    for s in (a, b):
        try:
            s.stop()
        except Exception:
            pass


def _hops(a, b):
    return [SshHop(host="127.0.0.1", port=a.port, user=a.user, auth="password", has_secret=True),
            SshHop(host="127.0.0.1", port=b.port, user=b.user, auth="password", has_secret=True)]


def _secrets(a, b):
    return lambda i: [a.password, b.password][i]


def _threads():
    return sum(1 for t in threading.enumerate() if t.name == "kelid-ssh-tunnel")


def _wait(cond, secs=10):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_two_hops_reach_the_target_through_both(chain, echo):
    a, b = chain
    t = open_tunnel(_hops(a, b), "127.0.0.1", echo.port, password_for=_secrets(a, b), verifier=lambda info: True)
    try:
        assert echo_roundtrip(t.port) == b"PING\r\n"
        assert ("127.0.0.1", b.port) in a.forward_requests          # A was asked to open the way to B ...
        assert ("127.0.0.1", echo.port) in b.forward_requests       # ... and B the way to the target
        assert ("127.0.0.1", echo.port) not in a.forward_requests   # the target is never asked of A
    finally:
        t.close()
    assert _wait(lambda: _threads() == 0)


def test_every_hop_is_verified_before_its_own_credentials_are_sent(chain, echo):
    a, b = chain
    seen = []

    def verifier(info):
        seen.append((info.hop, info.fingerprint, list(a.login_attempts), list(b.login_attempts)))
        return True
    t = open_tunnel(_hops(a, b), "127.0.0.1", echo.port, password_for=_secrets(a, b), verifier=verifier)
    t.close()
    assert [x[0] for x in seen] == [0, 1]
    assert seen[0][1] == a.fingerprint and seen[1][1] == b.fingerprint
    assert seen[0][2] == [] and seen[0][3] == []                        # hop 0: nothing sent to anyone yet
    assert len(seen[1][2]) == 1 and seen[1][3] == []                    # hop 1: only the bastion has a login; B has none yet


def test_refusing_the_second_host_key_stops_before_its_password_and_closes_the_first_hop(chain, echo):
    a, b = chain
    with pytest.raises(SshHostKeyRejected):
        open_tunnel(_hops(a, b), "127.0.0.1", echo.port, password_for=_secrets(a, b), verifier=lambda info: info.hop == 0)
    assert b.login_attempts == []
    assert _wait(lambda: _threads() == 0)


def test_a_changed_key_on_the_second_hop_is_that_hops_error(chain, echo):
    a, b = chain

    def verifier(info):
        if info.hop == 1:
            raise SshHostKeyChanged("The key of the inner server changed.")
        return True
    with pytest.raises(SshHostKeyChanged):
        open_tunnel(_hops(a, b), "127.0.0.1", echo.port, password_for=_secrets(a, b), verifier=verifier)
    assert b.login_attempts == [] and _wait(lambda: _threads() == 0)


def test_a_wrong_password_on_the_second_hop_names_it_and_leaks_nothing(chain, echo):
    a, b = chain
    bad = "s3cr3t-bad-inner"
    with pytest.raises(SshAuthFailed) as err:
        open_tunnel(_hops(a, b), "127.0.0.1", echo.port, password_for=lambda i: [a.password, bad][i], verifier=lambda info: True)
    text = str(err.value)
    assert f"127.0.0.1:{b.port}" in text and bad not in text and a.password not in text
    assert _wait(lambda: _threads() == 0)


def test_a_missing_secret_on_a_later_hop_connects_nowhere_further(chain, echo):
    a, b = chain
    with pytest.raises(SshAuthFailed):
        open_tunnel(_hops(a, b), "127.0.0.1", echo.port, password_for=lambda i: a.password if i == 0 else None,
                    verifier=lambda info: True)
    assert b.login_attempts == [] and _wait(lambda: _threads() == 0)


def test_a_bastion_that_will_not_forward_says_so(chain, echo):
    a, b = chain
    a.refuse_forwarding = True
    with pytest.raises(SshForwardRefused) as err:
        open_tunnel(_hops(a, b), "127.0.0.1", echo.port, password_for=_secrets(a, b), verifier=lambda info: True)
    assert f"127.0.0.1:{a.port}" in str(err.value)
    assert b.login_attempts == [] and _wait(lambda: _threads() == 0)


def test_hops_can_use_different_methods(chain, echo, tmp_path):
    a, b = chain
    key = asyncssh.generate_private_key("ssh-ed25519")
    path = tmp_path / "k"
    key.write_private_key(str(path))
    a.allow_password = False
    a.authorized_keys = [key.convert_to_public()]
    hops = _hops(a, b)
    hops[0] = SshHop(host="127.0.0.1", port=a.port, user=a.user, auth="key", key_path=str(path))
    t = open_tunnel(hops, "127.0.0.1", echo.port, password_for=lambda i: b.password if i == 1 else None, verifier=lambda info: True)
    try:
        assert echo_roundtrip(t.port) == b"PING\r\n"
        assert a.login_attempts == [] and len(b.login_attempts) == 1
    finally:
        t.close()


def test_losing_the_first_hop_ends_the_tunnel_and_calls_back(chain, echo):
    a, b = chain
    t = open_tunnel(_hops(a, b), "127.0.0.1", echo.port, password_for=_secrets(a, b), verifier=lambda info: True)
    fired = threading.Event()
    t.on_closed(fired.set)
    a.drop_connections()
    assert fired.wait(10) and _wait(lambda: not t.alive)
    t.close()
    assert _wait(lambda: _threads() == 0)


def test_close_leaves_no_thread_behind_after_many_chains(chain, echo):
    a, b = chain
    for _ in range(3):
        t = open_tunnel(_hops(a, b), "127.0.0.1", echo.port, password_for=_secrets(a, b), verifier=lambda info: True)
        echo_roundtrip(t.port)
        t.close()
    assert _wait(lambda: _threads() == 0)


def test_loops_and_overlong_chains_are_refused_before_any_connection(chain, echo):
    a, b = chain
    h = _hops(a, b)
    with pytest.raises(ValueError):
        open_tunnel([h[0], h[1], h[0]], "127.0.0.1", echo.port, verifier=lambda info: True)
    with pytest.raises(ValueError):
        open_tunnel([], "127.0.0.1", echo.port, verifier=lambda info: True)
    many = [SshHop(host=f"h{i}", user="u", auth="agent") for i in range(MAX_HOPS + 1)]
    with pytest.raises(ValueError):
        open_tunnel(many, "127.0.0.1", echo.port, verifier=lambda info: True)
    assert a.forward_requests == [] and a.login_attempts == [] and _threads() == 0
