"""Slice 7 of the SSH tunnel (ADR-0028): the SSH group of the Add/Edit server dialog."""
from dataclasses import replace

from kelid.domain.profile import ConnectionProfile
from kelid.domain.ssh import SshHop
from kelid.services.connection_tester import TestResult
from kelid.ui.server_dialog_presenter import ServerForm, form_from_profile, validate
from test_presenters import FakeDialogView, FakeSecrets, make

SSH = dict(ssh=True, ssh_host="bastion.example.com", ssh_port="22", ssh_user="deploy", ssh_auth="key",
           ssh_key_path="/home/u/.ssh/id_ed25519")


def _form(**kw):
    return ServerForm(name="a", **{**SSH, **kw})


def test_off_by_default_and_no_hops_without_the_box():
    prof, errors = validate(ServerForm(name="a"))
    assert not errors and prof.ssh == []
    prof, errors = validate(_form(ssh=False, ssh_host=""))
    assert not errors and prof.ssh == []


def test_valid_form_makes_one_hop():
    prof, errors = validate(_form())
    assert not errors
    assert prof.ssh == [SshHop(host="bastion.example.com", port=22, user="deploy", auth="key", key_path="/home/u/.ssh/id_ed25519")]


def test_required_fields_and_ranges():
    _, e = validate(_form(ssh_host="", ssh_user=" ", ssh_port="0", ssh_key_path=""))
    assert set(e) == {"ssh_host", "ssh_user", "ssh_port", "ssh_key_path"}
    _, e = validate(_form(ssh_auth="magic"))
    assert "ssh_auth" in e


def test_agent_and_password_need_no_key_file_and_drop_a_stale_one():
    prof, e = validate(_form(ssh_auth="agent", ssh_key_path=""))
    assert not e and prof.ssh[0].auth == "agent"
    prof, e = validate(_form(ssh_auth="password", ssh_key_path="/old/key"))
    assert not e and prof.ssh[0].key_path == ""


def test_secret_is_never_in_the_profile_file(tmp_path):
    p, v, store, sec, saved = make(tmp_path)
    v.form = _form(ssh_auth="password", ssh_secret="hunter2-ssh")
    p.on_opened(); v.form = _form(ssh_auth="password", ssh_secret="hunter2-ssh")
    p.on_save_clicked()
    prof = store.load()[0]
    assert prof.ssh[0].has_secret and sec.d[f"{prof.id}:ssh:0"] == "hunter2-ssh"
    assert "hunter2-ssh" not in (tmp_path / "p.json").read_text()


def test_agent_auth_saves_no_secret(tmp_path):
    p, v, store, sec, _ = make(tmp_path)
    p.on_opened(); v.form = _form(ssh_auth="agent", ssh_secret="typed-then-switched")
    p.on_save_clicked()
    assert not store.load()[0].ssh[0].has_secret and sec.d == {}


def test_editing_keeps_the_saved_secret_when_the_field_is_left_empty(tmp_path):
    prof = ConnectionProfile(name="a", ssh=[SshHop(host="b", user="u", auth="key", key_path="/k", has_secret=True)])
    p, v, store, sec, _ = make(tmp_path, profile=prof)
    sec.d[f"{prof.id}:ssh:0"] = "phrase"
    p.on_opened()
    assert v.ssh_ph.startswith("Saved in keychain")
    v.form = replace(v.form, name="renamed", ssh_secret="")
    p.on_save_clicked()
    assert store.load()[0].ssh[0].has_secret and sec.d[f"{prof.id}:ssh:0"] == "phrase"


def test_changing_the_method_drops_the_old_secret(tmp_path):
    prof = ConnectionProfile(name="a", ssh=[SshHop(host="b", user="u", auth="password", has_secret=True)])
    p, v, store, sec, _ = make(tmp_path, profile=prof)
    sec.d[f"{prof.id}:ssh:0"] = "pw"
    p.on_opened(); v.form = replace(v.form, ssh_auth="agent")
    p.on_save_clicked()
    assert not store.load()[0].ssh[0].has_secret and f"{prof.id}:ssh:0" not in sec.d


def test_turning_the_tunnel_off_removes_the_secret_and_the_hops(tmp_path):
    prof = ConnectionProfile(name="a", ssh=[SshHop(host="b", user="u", auth="password", has_secret=True)])
    p, v, store, sec, _ = make(tmp_path, profile=prof)
    sec.d[f"{prof.id}:ssh:0"] = "pw"
    p.on_opened(); v.form = replace(v.form, ssh=False)
    p.on_save_clicked()
    assert store.load()[0].ssh == [] and sec.d == {}


def test_form_round_trip():
    prof, _ = validate(_form())
    f = form_from_profile(prof)
    assert (f.ssh, f.ssh_host, f.ssh_user, f.ssh_auth, f.ssh_key_path) == (True, "bastion.example.com", "deploy", "key", "/home/u/.ssh/id_ed25519")
    assert form_from_profile(ConnectionProfile(name="x")).ssh is False


def test_toggle_and_auth_change_drive_the_view(tmp_path):
    p, v, *_ = make(tmp_path)
    p.on_opened()
    assert v.ssh_enabled is False
    v.form = replace(v.form, ssh=True)
    p.on_ssh_toggled(True)
    assert v.ssh_enabled is True
    v.form = replace(v.form, ssh_auth="agent")
    p.on_ssh_auth_changed("agent")
    assert v.ssh_auth == "agent"


def test_test_connection_passes_the_typed_or_saved_ssh_secret(tmp_path):
    seen = []
    prof = ConnectionProfile(name="a", ssh=[SshHop(host="b", user="u", auth="password", has_secret=True)])
    p, v, store, sec, _ = make(tmp_path, profile=prof, tester=lambda pr, pw, ssh=None: (seen.append((pr.ssh[0].host, ssh)), TestResult(True, "ok"))[1])
    sec.d[f"{prof.id}:ssh:0"] = "saved-pw"
    p.on_opened()
    v.form = replace(v.form, name="a")
    p.on_test_clicked()
    v.form = replace(v.form, ssh_secret="typed-pw")
    p.on_test_clicked()
    assert seen == [("b", "saved-pw"), ("b", "typed-pw")] and not store.load()
