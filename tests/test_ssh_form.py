"""Slice 7 of the SSH tunnel (ADR-0028): the SSH group of the Add/Edit server dialog."""
from dataclasses import replace

from kelid.domain.profile import ConnectionProfile
from kelid.domain.ssh import SshHop
from kelid.services.connection_tester import TestResult
from kelid.ui.server_dialog_presenter import ServerForm, SshHopForm, form_from_profile, validate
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
    assert seen == [("b", ["saved-pw"]), ("b", ["typed-pw"])] and not store.load()


def _forgetter(tmp_path, profile=None, removed=1):
    from kelid.services.profile_store import ProfileStore
    from kelid.ui.server_dialog_presenter import ServerDialogPresenter
    from test_presenters import sync_run
    calls = []
    v = FakeDialogView(); sec = FakeSecrets()
    p = ServerDialogPresenter(v, ProfileStore(tmp_path / "p.json"), sec, sync_run, profile, lambda x: None,
                              forget_host_keys=lambda h, port: (calls.append((h, port)), removed)[1])
    p.on_opened()
    return p, v, calls


def test_forget_host_key_removes_the_form_hosts_key_and_says_so(tmp_path):
    p, v, calls = _forgetter(tmp_path)
    v.form = _form(ssh_host="bastion.example.com", ssh_port="2222")
    p.on_forget_host_keys_clicked()
    assert calls == [("bastion.example.com", 2222)]
    assert v.status[-1][1] == "ok" and "bastion.example.com:2222" in v.status[-1][0] and "asks again" in v.status[-1][0]


def test_forget_host_key_also_covers_the_hops_the_form_does_not_edit(tmp_path):
    prof = ConnectionProfile(name="a", ssh=[SshHop(host="b1", user="u"), SshHop(host="b2", port=2200, user="u")])
    p, v, calls = _forgetter(tmp_path, prof)
    p.on_forget_host_keys_clicked()
    assert calls == [("b1", 22), ("b2", 2200)]


def test_forget_host_key_with_nothing_saved_or_bad_input(tmp_path):
    p, v, calls = _forgetter(tmp_path, removed=0)
    v.form = _form()
    p.on_forget_host_keys_clicked()
    assert v.status[-1][1] == "info" and "No trusted key" in v.status[-1][0]
    v.form = _form(ssh_port="abc")
    p.on_forget_host_keys_clicked()
    assert v.status[-1][1] == "error"
    v.form = _form(ssh_host="")
    calls.clear()
    p.on_forget_host_keys_clicked()
    assert calls == []


# ---- jump servers (more than one SSH server) ----
def _hop2(**kw):
    return SshHopForm(**{**dict(host="inner.example.com", port="22", user="svc", auth="password"), **kw})


def test_a_chain_validates_every_server_and_builds_the_hops_in_order():
    prof, e = validate(_form(ssh_more=[_hop2()]))
    assert not e and [h.host for h in prof.ssh] == ["bastion.example.com", "inner.example.com"]
    assert prof.ssh[1].auth == "password" and prof.ssh[1].key_path == ""


def test_errors_name_the_row_that_is_wrong():
    _, e = validate(_form(ssh_more=[_hop2(), _hop2(host="", port="0", user="", auth="key", key_path="")]))
    assert set(e) == {"ssh_more.1.host", "ssh_more.1.port", "ssh_more.1.user", "ssh_more.1.key_path"}


def test_a_loop_or_a_too_long_chain_is_an_error():
    _, e = validate(_form(ssh_host="A.example.com", ssh_more=[_hop2(host="a.example.com")]))
    assert "ssh_host" in e and "twice" in e["ssh_host"]
    from kelid.domain.ssh import MAX_HOPS
    _, e = validate(_form(ssh_more=[_hop2(host=f"h{i}") for i in range(MAX_HOPS)]))
    assert "at most" in e["ssh_host"]


def test_add_and_remove_a_jump_server_drive_the_view(tmp_path):
    p, v, *_ = make(tmp_path)
    p.on_opened()
    v.form = _form()
    p.on_ssh_add_hop_clicked()
    assert len(v.more_shown) == 1 and v.add_enabled is True
    v.form = replace(v.form, ssh_more=[_hop2(host="one"), _hop2(host="two")])
    p.on_ssh_remove_hop_clicked(0)
    assert [h.host for h in v.more_shown] == ["two"]
    p.on_ssh_remove_hop_clicked(9)                                  # out of range: nothing happens
    assert [h.host for h in v.more_shown] == ["two"]


def test_the_add_button_stops_at_the_cap(tmp_path):
    from kelid.domain.ssh import MAX_HOPS
    p, v, *_ = make(tmp_path)
    p.on_opened()
    v.form = _form(ssh_more=[_hop2(host=f"h{i}") for i in range(MAX_HOPS - 1)])
    v.more_shown = None
    p.on_ssh_add_hop_clicked()
    assert v.more_shown is None                                     # already at the limit: the view is not touched
    p.on_ssh_toggled(True)
    assert v.add_enabled is False


def test_each_hops_secret_is_saved_under_its_own_index_and_never_in_the_file(tmp_path):
    p, v, store, sec, _ = make(tmp_path)
    p.on_opened()
    v.form = _form(ssh_auth="password", ssh_secret="first-pw", ssh_more=[_hop2(secret="second-pw")])
    p.on_save_clicked()
    prof = store.load()[0]
    assert sec.d[f"{prof.id}:ssh:0"] == "first-pw" and sec.d[f"{prof.id}:ssh:1"] == "second-pw"
    assert all(h.has_secret for h in prof.ssh)
    text = (tmp_path / "p.json").read_text()
    assert "first-pw" not in text and "second-pw" not in text


def _chain_profile(sec):
    prof = ConnectionProfile(name="a", ssh=[SshHop(host="b0", user="u", auth="password", has_secret=True),
                                            SshHop(host="b1", user="u", auth="password", has_secret=True),
                                            SshHop(host="b2", user="u", auth="password", has_secret=True)])
    sec.d.update({f"{prof.id}:ssh:0": "pw0", f"{prof.id}:ssh:1": "pw1", f"{prof.id}:ssh:2": "pw2"})
    return prof


def test_removing_a_middle_server_moves_the_later_secret_to_its_new_index(tmp_path):
    from kelid.services.profile_store import ProfileStore
    from kelid.ui.server_dialog_presenter import ServerDialogPresenter
    from test_presenters import sync_run
    sec = FakeSecrets()
    prof = _chain_profile(sec)
    v = FakeDialogView(); store = ProfileStore(tmp_path / "p.json")
    p = ServerDialogPresenter(v, store, sec, sync_run, prof, lambda x: None)
    p.on_opened()
    assert [m.origin for m in v.form.ssh_more] == [1, 2]
    p.on_ssh_remove_hop_clicked(0)                                  # drop b1: b2 becomes hop 1
    p.on_save_clicked()
    saved = store.load()[0]
    assert [h.host for h in saved.ssh] == ["b0", "b2"] and all(h.has_secret for h in saved.ssh)
    assert sec.d[f"{prof.id}:ssh:0"] == "pw0" and sec.d[f"{prof.id}:ssh:1"] == "pw2"
    assert f"{prof.id}:ssh:2" not in sec.d                           # no stale secret is left behind


def test_test_connection_uses_the_saved_secret_of_every_hop(tmp_path):
    from kelid.services.profile_store import ProfileStore
    from kelid.ui.server_dialog_presenter import ServerDialogPresenter
    from test_presenters import sync_run
    seen = []
    sec = FakeSecrets()
    prof = _chain_profile(sec)
    v = FakeDialogView()
    p = ServerDialogPresenter(v, ProfileStore(tmp_path / "p.json"), sec, sync_run, prof, lambda x: None,
                              tester=lambda pr, pw, ssh=None: (seen.append(ssh), TestResult(True, "ok"))[1])
    p.on_opened()
    v.form = replace(v.form, name="a")
    p.on_test_clicked()
    assert seen == [["pw0", "pw1", "pw2"]]


def test_deleting_all_jump_servers_removes_their_secrets_only(tmp_path):
    from kelid.services.profile_store import ProfileStore
    from kelid.ui.server_dialog_presenter import ServerDialogPresenter
    from test_presenters import sync_run
    sec = FakeSecrets()
    prof = _chain_profile(sec)
    v = FakeDialogView(); store = ProfileStore(tmp_path / "p.json")
    p = ServerDialogPresenter(v, store, sec, sync_run, prof, lambda x: None)
    p.on_opened()
    v.form = replace(v.form, ssh_more=[])
    p.on_save_clicked()
    assert list(sec.d) == [f"{prof.id}:ssh:0"] and len(store.load()[0].ssh) == 1


def test_forget_host_key_covers_every_server_in_the_form(tmp_path):
    p, v, calls = _forgetter(tmp_path)
    v.form = _form(ssh_more=[_hop2(host="inner", port="2200")])
    p.on_forget_host_keys_clicked()
    assert calls == [("bastion.example.com", 22), ("inner", 2200)]


# ---- the real dialog ----
def test_the_real_dialog_adds_edits_and_removes_jump_servers(tmp_path):
    from PySide6.QtWidgets import QApplication
    from kelid.services.profile_store import ProfileStore
    from kelid.ui.server_dialog_presenter import ServerDialogPresenter
    from kelid.ui.server_dialog_view import ServerDialogView
    from test_presenters import sync_run
    QApplication.instance() or QApplication([])
    v = ServerDialogView()
    p = ServerDialogPresenter(v, ProfileStore(tmp_path / "p.json"), FakeSecrets(), sync_run, None, lambda x: None)
    v.set_presenter(p)
    p.on_opened()
    v.ssh.setChecked(True)
    assert v.ssh_add.isEnabled()
    v.ssh_add.click(); v.ssh_add.click()
    assert len(v._hop_rows) == 2
    v._hop_rows[0].host.setText("one"); v._hop_rows[1].host.setText("two")
    v._hop_rows[1].auth.setCurrentIndex(v._hop_rows[1].auth.findData("agent"))
    assert v._hop_rows[1].secret.isHidden() and v._hop_rows[1].key_row.isHidden()      # the agent needs neither
    assert [h.host for h in v.get_form().ssh_more] == ["one", "two"] and v.get_form().ssh_more[1].auth == "agent"
    v._hop_rows[0].remove.click()
    assert [h.host for h in v.get_form().ssh_more] == ["two"] and v.get_form().ssh_more[0].auth == "agent"
    v.ssh.setChecked(False)
    assert not v._hop_rows[0].isEnabled() and not v.ssh_add.isEnabled()
    v.set_ssh_more([])
    v.show_field_errors({"ssh_more.0.host": "x"})            # no row, no crash


def test_rebuilt_rows_keep_the_saved_secret_placeholder():
    from PySide6.QtWidgets import QApplication
    from kelid.ui.ssh_hop_row_widgets import SshHopRow
    QApplication.instance() or QApplication([])
    row = SshHopRow(2)
    row.set_hop(SshHopForm(host="one", saved=True, origin=1))
    again = SshHopRow(2)
    again.set_hop(row.get_hop())                    # what adding or removing another row does
    assert "keychain" in again.secret.placeholderText()
