"""Slice 6 of the SSH tunnel (ADR-0028): private key (with passphrase) and ssh-agent authentication."""
import os
import subprocess
import time

import pytest

pytest.importorskip("asyncssh")
import asyncssh

from kelid.domain.ssh import SshHop
from kelid.services.ssh_errors import SshAgentUnavailable, SshAuthFailed, SshPassphraseWrong
from kelid.services.ssh_tunnel import open_tunnel
from ssh_test_server import EchoServer, SshTestServer, echo_roundtrip

PASSPHRASE = "correct-battery-staple"


@pytest.fixture
def echo():
    e = EchoServer()
    yield e
    e.stop()


@pytest.fixture
def ssh():
    s = SshTestServer().start()
    s.allow_password = False
    yield s
    s.stop()


def _write_key(tmp_path, name="id_ed25519", passphrase=None, fmt="openssh"):
    key = asyncssh.generate_private_key("ssh-ed25519")
    path = tmp_path / name
    key.write_private_key(str(path), format_name=fmt, passphrase=passphrase)
    os.chmod(path, 0o600)
    return key, path


def _hop(ssh, auth, key_path=""):
    return SshHop(host="127.0.0.1", port=ssh.port, user=ssh.user, auth=auth, key_path=str(key_path))


def _go(ssh, echo, hop, secret=None):
    return open_tunnel([hop], "127.0.0.1", echo.port, password_for=lambda i: secret, verifier=lambda info: True)


def test_key_auth_without_a_passphrase(tmp_path, ssh, echo):
    key, path = _write_key(tmp_path)
    ssh.authorized_keys = [key.convert_to_public()]
    t = _go(ssh, echo, _hop(ssh, "key", path))
    try:
        assert echo_roundtrip(t.port) == b"PING\r\n"
    finally:
        t.close()


def test_key_auth_with_a_passphrase(tmp_path, ssh, echo):
    key, path = _write_key(tmp_path, passphrase=PASSPHRASE, fmt="pkcs8-pem")
    ssh.authorized_keys = [key.convert_to_public()]
    t = _go(ssh, echo, _hop(ssh, "key", path), PASSPHRASE)
    try:
        assert echo_roundtrip(t.port) == b"PING\r\n"
    finally:
        t.close()


@pytest.mark.parametrize("given", ["wrong-passphrase-123", None, ""])
def test_a_wrong_or_missing_passphrase_is_its_own_fatal_error_and_never_echoed(tmp_path, ssh, echo, given):
    key, path = _write_key(tmp_path, passphrase=PASSPHRASE, fmt="pkcs8-pem")
    ssh.authorized_keys = [key.convert_to_public()]
    with pytest.raises(SshPassphraseWrong) as err:
        _go(ssh, echo, _hop(ssh, "key", path), given)
    text = str(err.value)
    assert PASSPHRASE not in text and "wrong-passphrase-123" not in text
    assert ssh.key_attempts == []                     # nothing reached the server


def test_an_openssh_format_key_with_a_passphrase(tmp_path, ssh, echo):
    # what ssh-keygen writes by default: it needs the optional bcrypt library (asyncssh[bcrypt])
    pytest.importorskip("bcrypt")
    key, path = _write_key(tmp_path, passphrase=PASSPHRASE)
    ssh.authorized_keys = [key.convert_to_public()]
    t = _go(ssh, echo, _hop(ssh, "key", path), PASSPHRASE)
    try:
        assert echo_roundtrip(t.port) == b"PING\r\n"
    finally:
        t.close()
    with pytest.raises(SshPassphraseWrong):
        _go(ssh, echo, _hop(ssh, "key", path), "nope-nope-nope")


def test_a_key_the_server_does_not_know_is_an_auth_failure(tmp_path, ssh, echo):
    key, path = _write_key(tmp_path)
    other, _ = _write_key(tmp_path, "other")
    ssh.authorized_keys = [other.convert_to_public()]
    with pytest.raises(SshAuthFailed) as err:
        _go(ssh, echo, _hop(ssh, "key", path))
    assert "key" in str(err.value).lower()


def test_a_missing_or_garbage_key_file_is_an_auth_failure_that_connects_nowhere(tmp_path, ssh, echo):
    ssh.authorized_keys = [asyncssh.generate_private_key("ssh-ed25519").convert_to_public()]
    with pytest.raises(SshAuthFailed):
        _go(ssh, echo, _hop(ssh, "key", tmp_path / "nope"))
    junk = tmp_path / "junk"
    junk.write_text("this is not a key\n")
    with pytest.raises(SshAuthFailed):
        _go(ssh, echo, _hop(ssh, "key", junk))
    with pytest.raises(SshAuthFailed):
        _go(ssh, echo, _hop(ssh, "key", ""))
    assert ssh.key_attempts == [] and ssh.login_attempts == []


def test_key_auth_never_falls_back_to_a_password_or_to_default_keys(tmp_path, monkeypatch, ssh, echo):
    # a decoy default key in HOME that the server WOULD accept must not be used
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    decoy, _ = _write_key(home / ".ssh", "id_ed25519")
    other, path = _write_key(tmp_path, "mine")
    ssh.authorized_keys = [decoy.convert_to_public()]            # only the decoy is authorized
    monkeypatch.setenv("HOME", str(home))
    with pytest.raises(SshAuthFailed):
        _go(ssh, echo, _hop(ssh, "key", path), "ignored-password")
    assert ssh.login_attempts == []                              # the "password" was never offered


# ---- agent ----
def _have_agent_tools() -> bool:
    return all(subprocess.run(["which", t], capture_output=True).returncode == 0 for t in ("ssh-agent", "ssh-add"))


@pytest.fixture
def agent(tmp_path):
    if not _have_agent_tools():
        pytest.skip("ssh-agent and ssh-add are not installed")
    sock = tmp_path / "agent.sock"
    proc = subprocess.Popen(["ssh-agent", "-D", "-a", str(sock)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.time() + 5
    while not sock.exists() and time.time() < end:
        time.sleep(0.05)
    yield sock
    proc.terminate()
    proc.wait(5)


def _add_to_agent(sock, path):
    env = dict(os.environ, SSH_AUTH_SOCK=str(sock))
    subprocess.run(["ssh-add", str(path)], env=env, check=True, capture_output=True)


def test_agent_auth(tmp_path, monkeypatch, agent, ssh, echo):
    key, path = _write_key(tmp_path)
    _add_to_agent(agent, path)
    ssh.authorized_keys = [key.convert_to_public()]
    monkeypatch.setenv("SSH_AUTH_SOCK", str(agent))
    t = _go(ssh, echo, _hop(ssh, "agent"))
    try:
        assert echo_roundtrip(t.port) == b"PING\r\n"
    finally:
        t.close()


def test_agent_auth_without_an_agent_is_its_own_error_and_does_not_fall_back(tmp_path, monkeypatch, ssh, echo):
    key, path = _write_key(tmp_path)
    ssh.authorized_keys = [key.convert_to_public()]
    ssh.allow_password = True
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    with pytest.raises(SshAgentUnavailable):
        _go(ssh, echo, _hop(ssh, "agent"), "a-password")
    monkeypatch.setenv("SSH_AUTH_SOCK", str(tmp_path / "no-such-socket"))
    with pytest.raises(SshAgentUnavailable):
        _go(ssh, echo, _hop(ssh, "agent"), "a-password")
    assert ssh.key_attempts == [] and ssh.login_attempts == []


def test_an_agent_with_no_keys_or_the_wrong_key_fails_cleanly(tmp_path, monkeypatch, agent, ssh, echo):
    monkeypatch.setenv("SSH_AUTH_SOCK", str(agent))
    ssh.authorized_keys = [asyncssh.generate_private_key("ssh-ed25519").convert_to_public()]
    with pytest.raises(SshAuthFailed):                           # empty agent
        _go(ssh, echo, _hop(ssh, "agent"))
    _, path = _write_key(tmp_path)
    _add_to_agent(agent, path)
    with pytest.raises(SshAuthFailed):                           # the agent's key is not authorized
        _go(ssh, echo, _hop(ssh, "agent"))


def test_agent_tunnel_close_leaves_no_thread_or_descriptor(tmp_path, monkeypatch, agent, ssh, echo):
    key, path = _write_key(tmp_path)
    _add_to_agent(agent, path)
    ssh.authorized_keys = [key.convert_to_public()]
    monkeypatch.setenv("SSH_AUTH_SOCK", str(agent))
    t = _go(ssh, echo, _hop(ssh, "agent"))
    t.close()
    time.sleep(0.5)
    base = len(os.listdir("/proc/self/fd"))
    for _ in range(3):
        t = _go(ssh, echo, _hop(ssh, "agent"))
        echo_roundtrip(t.port)
        t.close()
    end = time.time() + 5
    while len(os.listdir("/proc/self/fd")) > base + 1 and time.time() < end:
        time.sleep(0.1)
    assert len(os.listdir("/proc/self/fd")) <= base + 1
