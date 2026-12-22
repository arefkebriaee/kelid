"""Slice 5 of the SSH tunnel (ADR-0028): Kelid's own known_hosts, the trust-on-first-use policy and the prompt."""
import os
import stat
import threading
import time

import pytest

pytest.importorskip("asyncssh")

from kelid.domain.ssh import SshHop
from kelid.services.host_key_policy import HostKeyPolicy
from kelid.services.known_hosts import KnownHosts
from kelid.services.ssh_errors import SshHostKeyChanged, SshHostKeyRejected
from kelid.services.ssh_tunnel import HostKeyInfo, open_tunnel
from kelid.ui.confirm_dialog_presenter import ConfirmSpec
from kelid.ui.host_key_asker import HostKeyAsker, host_key_spec
from ssh_test_server import EchoServer, SshTestServer, echo_roundtrip

INFO = HostKeyInfo(0, "bastion.example", 22, "ssh-ed25519", "SHA256:abc")


# ---- the file ----
def test_known_hosts_round_trip_and_mode(tmp_path):
    k = KnownHosts(tmp_path / "kelid" / "known_hosts")
    assert k.all() == []
    k.add("bastion.example", 22, "ssh-ed25519", "SHA256:abc")
    k.add("bastion.example", 2222, "ssh-ed25519", "SHA256:other")
    assert [x.fingerprint for x in k.for_host("BASTION.example", 22)] == ["SHA256:abc"]      # host names compare ignoring case
    assert stat.S_IMODE(os.stat(k.path).st_mode) == 0o600
    assert "bastion.example:22 ssh-ed25519 SHA256:abc" in k.path.read_text()


def test_adding_the_same_key_twice_keeps_one_line_and_two_types_can_coexist(tmp_path):
    k = KnownHosts(tmp_path / "known_hosts")
    k.add("h", 22, "ssh-ed25519", "SHA256:a")
    k.add("h", 22, "ssh-ed25519", "SHA256:a")
    k.add("h", 22, "ssh-rsa", "SHA256:b")
    assert len(k.all()) == 2


def test_forget_removes_one_host_only(tmp_path):
    k = KnownHosts(tmp_path / "known_hosts")
    k.add("a", 22, "ssh-ed25519", "SHA256:1")
    k.add("b", 22, "ssh-ed25519", "SHA256:2")
    assert k.forget("a", 22) == 1 and [x.host for x in k.all()] == ["b"]
    assert k.forget("a", 22) == 0


def test_garbage_lines_and_comments_are_ignored(tmp_path):
    p = tmp_path / "known_hosts"
    p.write_text("# comment\nnot a record\nh:22 ssh-ed25519 SHA256:ok 2026-01-01\nh:xx ssh-ed25519 SHA256:bad 2026-01-01\n")
    assert [x.fingerprint for x in KnownHosts(p).all()] == ["SHA256:ok"]


def test_the_users_own_ssh_known_hosts_is_never_touched(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    theirs = home / ".ssh" / "known_hosts"
    theirs.write_text("example.org ssh-ed25519 AAAA\n")
    before = theirs.read_text()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    KnownHosts().add("h", 22, "ssh-ed25519", "SHA256:x")
    assert theirs.read_text() == before and (home / ".config" / "kelid" / "known_hosts").exists()


# ---- the policy ----
def test_an_unknown_host_is_asked_and_remembered_only_when_accepted(tmp_path):
    k = KnownHosts(tmp_path / "known_hosts")
    asked = []
    assert HostKeyPolicy(k, lambda i: asked.append(i) or False)(INFO) is False
    assert k.all() == []                                         # a "no" stores nothing
    assert HostKeyPolicy(k, lambda i: asked.append(i) or True)(INFO) is True
    assert len(k.all()) == 1 and len(asked) == 2
    assert HostKeyPolicy(k, lambda i: pytest.fail("asked again"))(INFO) is True     # known now: no prompt


def test_no_prompter_means_refuse(tmp_path):
    assert HostKeyPolicy(KnownHosts(tmp_path / "known_hosts"), None)(INFO) is False


def test_a_changed_key_is_never_asked_and_never_accepted(tmp_path):
    k = KnownHosts(tmp_path / "known_hosts")
    k.add("bastion.example", 22, "ssh-ed25519", "SHA256:abc")
    pol = HostKeyPolicy(k, lambda i: pytest.fail("a changed key must not prompt"))
    with pytest.raises(SshHostKeyChanged) as err:
        pol(HostKeyInfo(0, "bastion.example", 22, "ssh-ed25519", "SHA256:EVIL"))
    text = str(err.value)
    assert "SHA256:abc" in text and "SHA256:EVIL" in text and str(k.path) in text
    with pytest.raises(SshHostKeyChanged):                       # another key type for a known host also blocks
        pol(HostKeyInfo(0, "bastion.example", 22, "ecdsa-sha2-nistp256", "SHA256:zzz"))
    assert len(k.all()) == 1


def test_algorithms_are_pinned_to_the_stored_types(tmp_path):
    k = KnownHosts(tmp_path / "known_hosts")
    pol = HostKeyPolicy(k, None)
    assert pol.algorithms("h", 22) is None
    k.add("h", 22, "ssh-ed25519", "SHA256:a")
    k.add("h", 22, "ssh-rsa", "SHA256:b")
    assert pol.algorithms("h", 22) == ["ssh-ed25519", "rsa-sha2-512", "rsa-sha2-256"]


# ---- the whole path through a real (in-process) SSH server ----
@pytest.fixture
def echo():
    e = EchoServer()
    yield e
    e.stop()


def _hop(s):
    return SshHop(host="127.0.0.1", port=s.port, user=s.user, auth="password")


def test_first_use_then_known_then_changed_key(tmp_path, echo):
    k = KnownHosts(tmp_path / "known_hosts")
    s = SshTestServer().start()
    port = s.port
    seen = []
    pw = lambda i: s.password                                    # noqa: E731
    # 1. first use: the user is asked and says yes
    t = open_tunnel([_hop(s)], "127.0.0.1", echo.port, password_for=pw, verifier=HostKeyPolicy(k, lambda i: seen.append(i) or True))
    assert echo_roundtrip(t.port) == b"PING\r\n"
    t.close()
    assert len(seen) == 1 and seen[0].fingerprint == s.fingerprint and k.all()[0].fingerprint == s.fingerprint
    # 2. second time: no prompt
    t = open_tunnel([_hop(s)], "127.0.0.1", echo.port, password_for=pw,
                    verifier=HostKeyPolicy(k, lambda i: pytest.fail("asked for a known host")))
    t.close()
    # 3. the server comes back with another key on the same port: blocked before any password is sent
    s.stop()
    other = SshTestServer(port=port).start()
    try:
        with pytest.raises(SshHostKeyChanged):
            open_tunnel([_hop(other)], "127.0.0.1", echo.port, password_for=pw,
                        verifier=HostKeyPolicy(k, lambda i: pytest.fail("a changed key must not prompt")))
        assert other.login_attempts == []
        assert len(k.all()) == 1                                  # the stored key was not replaced
    finally:
        other.stop()


def test_a_refused_first_use_stores_nothing_and_sends_no_password(tmp_path, echo):
    k = KnownHosts(tmp_path / "known_hosts")
    s = SshTestServer().start()
    try:
        with pytest.raises(SshHostKeyRejected):
            open_tunnel([_hop(s)], "127.0.0.1", echo.port, password_for=lambda i: s.password,
                        verifier=HostKeyPolicy(k, lambda i: False))
        assert s.login_attempts == [] and k.all() == []
    finally:
        s.stop()


# ---- the prompt across threads ----
class FakeUi:
    """Stands in for the UI thread: runs posted jobs on a separate thread, like the Qt event loop would."""
    def __init__(self, answer):
        self.answer, self.specs = answer, []

    def post(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def ask(self, spec: ConfirmSpec, on_accepted):
        self.specs.append(spec)
        if self.answer:
            on_accepted()


def test_the_asker_returns_yes_only_when_the_dialog_accepts():
    ui = FakeUi(True)
    assert HostKeyAsker(ui.post, ui.ask, "stage", "stage")(INFO) is True
    ui = FakeUi(False)                                           # Cancel, Esc or a closed window: the dialog returns unaccepted
    assert HostKeyAsker(ui.post, ui.ask, "stage", "stage")(INFO) is False


def test_the_prompt_shows_host_fingerprint_server_name_and_a_safe_default():
    spec = host_key_spec(INFO, "stage-redis", "stage")
    assert "bastion.example:22" in spec.body and "SHA256:abc" in spec.body and "stage-redis" in spec.body
    assert "Nothing, not even your password, has been sent yet" in spec.body
    assert spec.ok_label == "Trust and connect" and spec.decision is True and spec.expected is None


def test_the_prompt_says_which_jump_server_it_is_about():
    from dataclasses import replace
    assert "jump server" not in host_key_spec(INFO, "s", "dev").body
    assert "jump server 2" in host_key_spec(replace(INFO, hop=1), "s", "dev").body


def test_a_prompt_nobody_answers_times_out_as_no():
    never = HostKeyAsker(lambda fn: None, lambda *_: None, "s", "dev", timeout=0.3)
    started = time.time()
    assert never(INFO) is False and time.time() - started < 3


def test_closing_the_session_releases_a_waiting_prompt():
    asker = HostKeyAsker(lambda fn: None, lambda *_: None, "s", "dev", timeout=30)
    result = []
    t = threading.Thread(target=lambda: result.append(asker(INFO)), daemon=True)
    t.start()
    time.sleep(0.2)
    asker.cancel_all()
    t.join(5)
    assert result == [False]
