"""Update check (ADR-0027): the signed-manifest rules, the opt-in gate and the fetcher's address rules. No network."""
import base64
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

import kelid
from kelid.domain.update_check import ManifestError, UpdateSettings, Version, evaluate
from kelid.services.update_fetcher import FetchError, HttpsFetcher, MANIFEST_URLS, NotPublished, check_url
from kelid.services.update_service import UpdateService
from kelid.services.update_store import UpdateStore
from kelid.services.update_verify import PINNED_KEYS, PinnedKeyVerifier

NOW = 1_800_000_000.0
KEY, OTHER = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()


def _pub(k) -> str:
    return base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def envelope(key=KEY, **over) -> bytes:
    p = {"schema": 1, "channel": "stable", "version": "0.9.0", "sequence": 5,
         "published_at": "2027-01-01T00:00:00Z", "expires": (datetime.fromtimestamp(NOW, timezone.utc) + timedelta(days=30)).isoformat(),
         "notes": "Fixes.", "notes_url": "https://github.com/arefkebriaee/kelid/releases/tag/v0.9.0"}
    p.update(over)
    raw = json.dumps(p).encode()
    return json.dumps({"payload": base64.b64encode(raw).decode(), "signature": base64.b64encode(key.sign(raw)).decode()}).encode()


class Fetcher:
    def __init__(self, data=b"", exc=None):
        self.data, self.exc, self.calls = data, exc, []

    def fetch(self, url):
        self.calls.append(url)
        if self.exc:
            raise self.exc
        return self.data


@pytest.fixture
def make(tmp_path):
    def build(data=b"", exc=None, current="0.0.1", **settings):
        store = UpdateStore(tmp_path / "update.json")
        if settings:
            store.update(**settings)
        f = Fetcher(data, exc)
        return UpdateService(f, PinnedKeyVerifier([_pub(KEY)]), store, current, clock=lambda: NOW), f, store
    return build


def test_version_order_and_prereleases():
    assert Version("0.9.0") > Version("0.0.1") > Version("0.0.1rc1") > Version("0.0.1b2") > Version("0.0.1a9")
    assert Version("0.10.0") > Version("0.9.9")
    for bad in ("1.0", "v1.0.0", "1.0.0-beta", "", "1.0.0.0"):
        with pytest.raises(ValueError):
            Version(bad)


def test_package_version_matches_pyproject():
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert f'version = "{kelid.__version__}"' in text


def test_default_settings_make_no_request(make):
    svc, fetcher, _ = make(envelope())
    assert svc.settings().enabled is False
    assert svc.is_due() is False
    assert svc.check(manual=False).status == "disabled"
    assert fetcher.calls == []                              # NFR-SEC-003: nothing is contacted by default


def test_manual_check_works_without_opt_in_and_uses_the_channel_url(make):
    svc, fetcher, _ = make(envelope())
    r = svc.check(manual=True)
    assert r.status == "available" and r.info.version == "0.9.0"
    assert fetcher.calls == [MANIFEST_URLS["stable"]]


def test_opt_in_makes_one_check_a_day(make):
    svc, fetcher, store = make(envelope(), enabled=True)
    assert svc.is_due()
    svc.record(svc.check(manual=False))
    assert not svc.is_due() and store.load().last_check == NOW and store.load().highest_sequence == 5
    assert len(fetcher.calls) == 1


def test_up_to_date_and_older_manifest_versions(make):
    assert make(envelope(version="0.0.1"))[0].check(True).status == "up_to_date"
    assert make(envelope(version="0.0.1rc1"))[0].check(True).status == "up_to_date"      # never a downgrade notice
    assert make(envelope(version="0.0.0"))[0].check(True).status == "up_to_date"


@pytest.mark.parametrize("label,data,code", [
    ("wrong key", envelope(key=OTHER), "bad_signature"),
    ("tampered payload", None, "bad_signature"),
    ("wrong channel", envelope(channel="beta"), "wrong_channel"),
    ("expired", envelope(expires="2020-01-01T00:00:00Z"), "expired"),
    ("replayed sequence", envelope(sequence=2), "replay"),
    ("unknown schema", envelope(schema=2), "schema"),
    ("bad version", envelope(version="9"), "malformed"),
    ("http notes url", envelope(notes_url="http://github.com/x"), "bad_url"),
    ("foreign notes url", envelope(notes_url="https://evil.example/x"), "bad_url"),
    ("lookalike host", envelope(notes_url="https://github.com.evil.example/x"), "bad_url"),
    ("userinfo in url", envelope(notes_url="https://github.com@evil.example/x"), "bad_url"),
    ("bool sequence", envelope(sequence=True), "malformed"),
    ("not json", b"nope", "malformed"),
    ("not an object", b"[]", "malformed"),
    ("too large", b" " * 70000, "too_large"),
])
def test_manifest_refusals(label, data, code):
    if data is None:
        env = json.loads(envelope())
        raw = base64.b64decode(env["payload"]).replace(b"0.9.0", b"9.9.9")
        data = json.dumps({"payload": base64.b64encode(raw).decode(), "signature": env["signature"]}).encode()
    with pytest.raises(ManifestError) as e:
        evaluate(data, verify=PinnedKeyVerifier([_pub(KEY)]), channel="stable", current="0.0.1",
                 settings=UpdateSettings(highest_sequence=3), now=datetime.fromtimestamp(NOW, timezone.utc))
    assert e.value.code == code, label


def test_failed_checks_show_no_notice_and_keep_the_sequence(make):
    svc, _, store = make(envelope(key=OTHER), highest_sequence=3)
    r = svc.check(True)
    assert r.status == "failed" and "trusted key" in r.reason
    svc.record(r)
    assert store.load().highest_sequence == 3 and store.load().last_check == NOW


def test_network_failure_is_a_quiet_failure(make):
    r = make(exc=FetchError("down"))[0].check(True)
    assert r.status == "failed" and "reach" in r.reason


def test_sequence_never_goes_down(make):
    svc, _, store = make(envelope(sequence=7, version="0.0.1"), highest_sequence=9)
    assert svc.check(True).status == "failed"                # sequence 7 < 9
    svc2, _, store2 = make(envelope(sequence=12), highest_sequence=9)
    svc2.record(svc2.check(True))
    assert store2.load().highest_sequence == 12


def test_urgent_when_below_min_supported(make):
    r = make(envelope(min_supported="0.5.0"))[0].check(True)
    assert r.info.urgent is True
    assert make(envelope(min_supported="0.0.1"))[0].check(True).info.urgent is False


def test_notes_are_plain_text_and_capped(make):
    r = make(envelope(notes="ok\x1b[31m<b>x</b>\n" + "y" * 5000))[0].check(True)
    assert "\x1b" not in r.info.notes and len(r.info.notes) <= 2000


def test_unconfigured_build_never_requests(make, tmp_path):
    f = Fetcher(envelope())
    svc = UpdateService(f, PinnedKeyVerifier([]), UpdateStore(tmp_path / "u.json"), "0.0.1", configured=False)
    UpdateStore(tmp_path / "u.json").update(enabled=True)
    assert svc.is_due() is False
    assert svc.check(True).status == "failed" and f.calls == []


def test_store_survives_garbage(tmp_path):
    p = tmp_path / "update.json"
    p.write_text("{not json")
    assert UpdateStore(p).load() == UpdateSettings()
    p.write_text(json.dumps({"enabled": "yes", "channel": "evil", "highest_sequence": "x", "last_check": True}))
    s = UpdateStore(p).load()
    assert s.enabled is False and s.channel == "stable" and s.highest_sequence == 0


@pytest.mark.parametrize("url,ok", [
    ("https://github.com/a/b/releases/latest/download/m.json", True),
    ("https://objects.githubusercontent.com/x", True),
    ("http://github.com/x", False), ("https://evil.example/x", False), ("https://github.com.evil.example/x", False),
    ("https://user@github.com/x", False), ("https://github.com:8443/x", False), ("file:///etc/passwd", False), ("ftp://github.com/x", False),
])
def test_fetch_address_rules(url, ok):
    if ok:
        check_url(url)
    else:
        with pytest.raises(FetchError):
            check_url(url)


def test_manifest_urls_are_allowed_and_carry_no_query():
    for u in MANIFEST_URLS.values():
        check_url(u)
        assert "?" not in u


def test_two_distinct_valid_keys_are_pinned():
    assert len(PINNED_KEYS) == 2 and len(set(PINNED_KEYS)) == 2
    assert PinnedKeyVerifier(PINNED_KEYS).configured                      # each is a valid 32-byte Ed25519 key


def test_signing_tool_output_passes_the_app_checks(tmp_path):
    spec = importlib.util.spec_from_file_location("sign_manifest", Path(__file__).resolve().parents[1] / "packaging" / "sign_manifest.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    keyfile, out = tmp_path / "k.pem", tmp_path / "m.json"

    class A:  # noqa: D401
        pass
    a = A()
    a.out = str(keyfile)
    tool.keygen(a)
    s = A()
    s.key, s.channel, s.version, s.sequence, s.notes_url, s.notes, s.min_supported, s.days, s.out = (
        str(keyfile), "stable", "0.9.0", 1, "https://github.com/arefkebriaee/kelid/releases/tag/v0.9.0", "n", "", 30, str(out))
    s.appimage, s.tag = [], ""
    tool.sign(s)
    pub = serialization.load_pem_private_key(keyfile.read_bytes(), password=None).public_key()
    pub_b64 = base64.b64encode(pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    info, seq = evaluate(out.read_bytes(), verify=PinnedKeyVerifier([pub_b64]), channel="stable", current="0.0.1",
                         settings=UpdateSettings(), now=datetime.now(timezone.utc))
    assert info.version == "0.9.0" and seq == 1
    with pytest.raises(FileExistsError):                    # keygen never overwrites a key
        tool.keygen(a)


def test_404_says_nothing_is_published_yet(make):
    r = make(exc=NotPublished("not found"))[0].check(True)
    assert r.status == "failed" and "No update information has been published yet" in r.reason and "stable" in r.reason
    assert "reach" not in make(exc=NotPublished("x"))[0].check(True).reason


def test_http_errors_map_to_the_right_exception():
    import urllib.error

    def opener(code):
        class O:
            def open(self, req, timeout): raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)
        return O()
    f = HttpsFetcher()
    for code, exc in ((404, NotPublished), (500, FetchError)):
        f._opener = opener(code)
        with pytest.raises(exc) as e:
            f.fetch(MANIFEST_URLS["stable"])
        assert (type(e.value) is NotPublished) == (code == 404)
