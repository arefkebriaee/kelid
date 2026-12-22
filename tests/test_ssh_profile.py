"""Slice 1 of the SSH tunnel (ADR-0028): the profile model and its storage. No tunnel exists yet."""
import json

import pytest

from kelid.domain.profile import ConnectionProfile
from kelid.domain.ssh import SSH_AUTHS, SshHop
from kelid.services.profile_store import ProfileStore, ProfileStoreError


def test_a_profile_has_no_tunnel_by_default():
    assert ConnectionProfile(name="x").ssh == []


def test_hops_round_trip_through_a_dict():
    p = ConnectionProfile(name="x", ssh=[SshHop(host="bastion", user="deploy", auth="key", key_path="/home/u/.ssh/id_ed25519"),
                                         SshHop(host="inner", port=2222, user="ops", auth="agent")])
    q = ConnectionProfile.from_dict(json.loads(json.dumps(p.to_dict())))
    assert q.ssh == p.ssh
    assert q.ssh[1].port == 2222 and q.ssh[0].port == 22


def test_a_hop_defaults_to_key_auth_and_holds_no_secret():
    hop = SshHop(host="b", user="u")
    assert hop.auth == "key" and hop.has_secret is False
    assert "password" not in hop.to_dict() and "passphrase" not in hop.to_dict()


def test_old_profiles_without_the_field_load_unchanged():
    old = {"name": "old", "host": "10.0.0.1", "port": 6380, "id": "abc"}
    p = ConnectionProfile.from_dict(old)
    assert p.ssh == [] and p.host == "10.0.0.1"


@pytest.mark.parametrize("bad", [
    "bastion",                                               # not a list
    [["bastion"]],                                           # a hop that is not an object
    [{"host": "", "user": "u"}],                             # no host
    [{"host": "b", "user": "u", "auth": "magic"}],           # unknown auth
    [{"host": "b", "user": "u", "port": 0}],
    [{"host": "b", "user": "u", "port": 70000}],
    [{"host": "b", "user": "u", "port": "22"}],              # not an int
    [{"host": "b", "user": "u"}] * 5,                        # chain longer than the cap (4)
    [{"host": "b", "user": "u"}, {"host": "B", "user": "v"}],   # the same server twice: a loop
])
def test_a_damaged_ssh_field_is_refused_not_dropped(bad):
    # dropping it would make Kelid connect straight to Redis, around the tunnel the user configured
    with pytest.raises(ValueError):
        ConnectionProfile.from_dict({"name": "x", "ssh": bad})


def test_unknown_keys_inside_a_hop_are_ignored():
    p = ConnectionProfile.from_dict({"name": "x", "ssh": [{"host": "b", "user": "u", "future_field": 1}]})
    assert p.ssh[0].host == "b"


def test_the_known_auth_methods():
    assert SSH_AUTHS == ("key", "agent", "password")


def test_store_keeps_version_1_without_tunnels_and_writes_2_with_them(tmp_path):
    store = ProfileStore(tmp_path / "profiles.json")
    store.save_all([ConnectionProfile(name="plain")])
    assert json.loads(store.path.read_text())["version"] == 1
    store.save_all([ConnectionProfile(name="plain"), ConnectionProfile(name="tun", ssh=[SshHop(host="b", user="u")])])
    assert json.loads(store.path.read_text())["version"] == 2
    loaded = store.load()
    assert [p.name for p in loaded] == ["plain", "tun"] and loaded[1].ssh[0].host == "b"


def test_store_refuses_a_file_from_a_newer_kelid(tmp_path):
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps({"version": 99, "profiles": [{"name": "x"}]}))
    with pytest.raises(ProfileStoreError):
        ProfileStore(path).load()


def test_store_never_writes_secrets(tmp_path):
    store = ProfileStore(tmp_path / "profiles.json")
    store.save_all([ConnectionProfile(name="t", ssh=[SshHop(host="b", user="u", auth="password", has_secret=True)])])
    text = store.path.read_text()
    assert "has_secret" in text and "passphrase" not in text.replace("has_secret", "")


def test_a_newer_file_is_not_overwritten_by_a_save(tmp_path):
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps({"version": 99, "profiles": [{"name": "keep me"}]}))
    with pytest.raises(OSError):
        ProfileStore(path).upsert(ConnectionProfile(name="new"))
    assert "keep me" in path.read_text()
