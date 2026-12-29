"""In-app AppImage update (ADR-0027 stage 2): signed assets, download checks, smoke test, atomic swap, probation and rollback."""
import base64
import hashlib
import importlib.util
import io
import json
import os
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from kelid.domain.update_check import ManifestError, UpdateAsset, UpdateInfo, UpdateSettings, evaluate
from kelid.services.update_download import DownloadError, HttpsDownloader
from kelid.services.update_health import UpdateHealth
from kelid.services.update_install import (InstallError, UpdateInstaller, detect_appimage, restart_environment, run_smoke,
                                           start_detached)
from kelid.services.update_verify import PinnedKeyVerifier
from kelid.ui.update_banner_presenter import UpdateBannerPresenter

NEW = b"#!/bin/sh\necho 0.0.2\n"
OLD = b"#!/bin/sh\necho 0.0.1\n"
SHA = hashlib.sha256(NEW).hexdigest()
URL = "https://github.com/arefkebriaee/kelid/releases/download/v0.0.2/Kelid-0.0.2-x86_64.AppImage"
ASSET = UpdateAsset("Kelid-0.0.2-x86_64.AppImage", URL, len(NEW), SHA)
INFO = UpdateInfo("0.0.2", "n", "https://github.com/arefkebriaee/kelid/releases", 1, assets=(ASSET,))
KEY = Ed25519PrivateKey.generate()


class FakeOpener:
    def __init__(self, data: bytes, repeat=False):
        self.data = data

    def open(self, req, timeout):
        class R(io.BytesIO):
            def __enter__(s): return s
            def __exit__(s, *a): s.close()
        return R(self.data)


class FakeDownloader:
    def __init__(self, data=NEW): self.data, self.calls = data, 0

    def download(self, url, dest, size, sha256, progress, cancelled):
        self.calls += 1
        dest.write_bytes(self.data)
        progress(len(self.data), size)


def noop(*_): pass


@pytest.fixture
def app_dir(tmp_path):
    f = tmp_path / "Kelid-0.0.1-x86_64.AppImage"
    f.write_bytes(OLD)
    f.chmod(0o755)
    return f


def installer(target, dl=None, health=None, smoke=None, **kw):
    return UpdateInstaller(target, dl or FakeDownloader(), health=health, smoke=smoke or (lambda p, v: None), arch="x86_64",
                           free_bytes=lambda p: 10**12, **kw)


# ---- manifest assets ---------------------------------------------------------------------------------------------
def envelope(**over):
    p = {"schema": 1, "channel": "stable", "version": "0.0.2", "sequence": 1,
         "expires": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
         "notes_url": "https://github.com/arefkebriaee/kelid/releases",
         "assets": [{"name": ASSET.name, "url": URL, "size": ASSET.size, "sha256": SHA}]}
    p.update(over)
    raw = json.dumps(p).encode()
    return json.dumps({"payload": base64.b64encode(raw).decode(), "signature": base64.b64encode(KEY.sign(raw)).decode()}).encode()


def ev(data):
    from cryptography.hazmat.primitives import serialization
    pub = base64.b64encode(KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    return evaluate(data, verify=PinnedKeyVerifier([pub]), channel="stable", current="0.0.1", settings=UpdateSettings(),
                    now=datetime.now(timezone.utc))


def test_signed_assets_are_parsed():
    info, _ = ev(envelope())
    assert info.assets == (ASSET,)
    assert ev(envelope(assets=None))[0].assets == () and ev(json.loads(envelope()) and envelope(assets=[]))[0].assets == ()


@pytest.mark.parametrize("bad", [
    {"name": "evil.sh"}, {"name": "../Kelid-0.0.2-x86_64.AppImage"},
    {"url": "http://github.com/a/b/Kelid-0.0.2-x86_64.AppImage"}, {"url": "https://evil.example/Kelid-0.0.2-x86_64.AppImage"},
    {"url": "https://github.com.evil.example/Kelid-0.0.2-x86_64.AppImage"}, {"url": "https://github.com/x/other.AppImage"},
    {"url": URL + "?x=1"}, {"size": 0}, {"size": 10**10}, {"size": True}, {"sha256": "ABC"}, {"sha256": "z" * 64},
])
def test_bad_assets_refuse_the_whole_manifest(bad):
    a = {"name": ASSET.name, "url": URL, "size": ASSET.size, "sha256": SHA}
    a.update(bad)
    with pytest.raises(ManifestError) as e:
        ev(envelope(assets=[a]))
    assert e.value.code == "bad_asset"


def test_too_many_assets_refused():
    a = {"name": ASSET.name, "url": URL, "size": ASSET.size, "sha256": SHA}
    with pytest.raises(ManifestError):
        ev(envelope(assets=[a] * 9))


# ---- where an update may be installed ----------------------------------------------------------------------------
def test_detect_appimage(app_dir, tmp_path):
    assert detect_appimage({"APPIMAGE": str(app_dir)}) == app_dir
    assert detect_appimage({}) is None and detect_appimage({"APPIMAGE": ""}) is None
    assert detect_appimage({"APPIMAGE": str(tmp_path / "missing.AppImage")}) is None
    other = tmp_path / "kelid"
    other.write_bytes(b"x")
    assert detect_appimage({"APPIMAGE": str(other)}) is None                         # not an .AppImage file


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_read_only_location_is_not_installable(app_dir):
    app_dir.parent.chmod(0o555)
    try:
        assert detect_appimage({"APPIMAGE": str(app_dir)}) is None
    finally:
        app_dir.parent.chmod(0o755)


def test_asset_selection_by_arch_and_availability(app_dir):
    assert installer(app_dir).asset_for(INFO) == ASSET
    assert installer(None).asset_for(INFO) is None and installer(None).available is False
    assert UpdateInstaller(app_dir, FakeDownloader(), arch="aarch64").asset_for(INFO) is None
    assert installer(app_dir).asset_for(UpdateInfo("0.0.2", "", "u", 1)) is None       # a manifest without packages: notify only


# ---- download ----------------------------------------------------------------------------------------------------
def dl(data, tmp_path, size=None, sha=None, cancelled=lambda: False):
    d = HttpsDownloader(opener=FakeOpener(data))
    dest = tmp_path / "out"
    d.download(URL, dest, len(NEW) if size is None else size, sha or SHA, noop, cancelled)
    return dest


def test_download_good(tmp_path):
    assert dl(NEW, tmp_path).read_bytes() == NEW


@pytest.mark.parametrize("label,data,kw,msg", [
    ("tampered", b"#!/bin/sh\necho 6.6.6\n", {}, "checksum"),
    ("short", NEW[:-3], {}, "incomplete"),
    ("long", NEW + b"x", {}, "larger"),
    ("wrong hash", NEW, {"sha": "0" * 64}, "checksum"),
])
def test_download_refusals_leave_no_file(tmp_path, label, data, kw, msg):
    with pytest.raises(DownloadError, match=msg):
        dl(data, tmp_path, **kw)
    assert not (tmp_path / "out").exists()


def test_download_cancel_and_address_rules(tmp_path):
    with pytest.raises(DownloadError, match="cancelled"):
        dl(NEW, tmp_path, cancelled=lambda: True)
    assert not (tmp_path / "out").exists()
    for bad in ("http://github.com/x", "https://evil.example/x", "file:///etc/passwd"):
        with pytest.raises(DownloadError):
            HttpsDownloader(opener=FakeOpener(NEW)).download(bad, tmp_path / "o2", 1, SHA, noop, lambda: False)


def test_download_never_overwrites_an_existing_file(tmp_path):
    (tmp_path / "out").write_bytes(b"keep")
    with pytest.raises(DownloadError):
        dl(NEW, tmp_path)
    assert (tmp_path / "out").read_bytes() == b"keep"


# ---- install: swap, keep previous, refuse -----------------------------------------------------------------------
def test_install_swaps_in_place_and_keeps_the_previous_file(app_dir, tmp_path):
    health = UpdateHealth(tmp_path / "pending.json")
    r = installer(app_dir, health=health).install(INFO, ASSET, "0.0.1", noop, lambda: False)
    assert app_dir.read_bytes() == NEW and r.path == app_dir and r.prev.read_bytes() == OLD
    assert r.prev.name == app_dir.name + ".prev"
    assert stat.S_IMODE(app_dir.stat().st_mode) == 0o755
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".")) == []      # no staging leftovers
    assert health.on_start("0.0.2") == "probation"


def test_second_update_replaces_the_old_prev(app_dir):
    installer(app_dir).install(INFO, ASSET, "0.0.1", noop, lambda: False)
    app_dir.with_name(app_dir.name + ".prev").write_bytes(b"older")
    installer(app_dir).install(INFO, ASSET, "0.0.2", noop, lambda: False)
    assert app_dir.with_name(app_dir.name + ".prev").read_bytes() == NEW


def test_failed_smoke_test_changes_nothing(app_dir, tmp_path):
    def smoke(p, v): raise InstallError("The new version could not be started, so it was not installed.")
    with pytest.raises(InstallError, match="not installed"):
        installer(app_dir, smoke=smoke).install(INFO, ASSET, "0.0.1", noop, lambda: False)
    assert app_dir.read_bytes() == OLD and not app_dir.with_name(app_dir.name + ".prev").exists()
    assert list(tmp_path.glob(".*")) == []


def test_download_failure_changes_nothing(app_dir):
    class Bad:
        def download(self, *a): raise DownloadError("The downloaded package does not match its signed checksum.")
    with pytest.raises(InstallError, match="checksum"):
        installer(app_dir, dl=Bad()).install(INFO, ASSET, "0.0.1", noop, lambda: False)
    assert app_dir.read_bytes() == OLD


def test_no_disk_space_is_refused_before_downloading(app_dir):
    d = FakeDownloader()
    with pytest.raises(InstallError, match="disk space"):
        UpdateInstaller(app_dir, d, arch="x86_64", free_bytes=lambda p: 1).install(INFO, ASSET, "0.0.1", noop, lambda: False)
    assert d.calls == 0


def test_real_smoke_test_runs_the_new_file(tmp_path):
    f = tmp_path / "ok.AppImage"
    f.write_bytes(NEW)
    f.chmod(0o755)
    run_smoke(f, "0.0.2")
    with pytest.raises(InstallError):
        run_smoke(f, "0.0.9")                                  # reports another version
    bad = tmp_path / "bad.AppImage"
    bad.write_bytes(b"#!/bin/sh\nexit 3\n")
    bad.chmod(0o755)
    with pytest.raises(InstallError):
        run_smoke(bad, "0.0.2")
    notexec = tmp_path / "x.AppImage"
    notexec.write_bytes(NEW)
    with pytest.raises(InstallError):
        run_smoke(notexec, "0.0.2")


def test_version_flag_answers_without_qt():
    import subprocess
    r = subprocess.run([sys.executable, "-m", "kelid", "--version"], capture_output=True, text=True,
                       env={"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "PATH": ""})
    import kelid
    assert r.stdout.strip() == kelid.__version__ and r.returncode == 0


# ---- probation and rollback --------------------------------------------------------------------------------------
def test_probation_then_rollback_after_three_unhealthy_starts(app_dir, tmp_path):
    health = UpdateHealth(tmp_path / "pending.json")
    installer(app_dir, health=health).install(INFO, ASSET, "0.0.1", noop, lambda: False)
    assert [health.on_start("0.0.2") for _ in range(3)] == ["probation", "probation", "rollback"]
    path, back_to = health.rollback()
    assert path == app_dir and back_to == "0.0.1" and app_dir.read_bytes() == OLD
    assert not app_dir.with_name(app_dir.name + ".prev").exists() and not health.path.exists()
    assert health.on_start("0.0.1") == "none"


def test_healthy_start_clears_probation(app_dir, tmp_path):
    health = UpdateHealth(tmp_path / "pending.json")
    installer(app_dir, health=health).install(INFO, ASSET, "0.0.1", noop, lambda: False)
    assert health.on_start("0.0.2") == "probation"
    health.mark_healthy("0.0.2")
    assert health.on_start("0.0.2") == "none"


def test_the_old_version_quitting_does_not_clear_the_new_versions_probation(app_dir, tmp_path):
    """Update now > Restart now: the old process quits cleanly after the swap. That must not count as the new version being healthy."""
    health = UpdateHealth(tmp_path / "pending.json")
    installer(app_dir, health=health).install(INFO, ASSET, "0.0.1", noop, lambda: False)
    health.mark_healthy("0.0.1")                                     # the old process's aboutToQuit
    assert health.path.exists()
    assert health.on_start("0.0.2") == "probation"
    health.mark_healthy("0.0.2")
    assert not health.path.exists()


def test_running_another_version_clears_the_marker(app_dir, tmp_path):
    health = UpdateHealth(tmp_path / "pending.json")
    installer(app_dir, health=health).install(INFO, ASSET, "0.0.1", noop, lambda: False)
    assert health.on_start("0.0.1") == "none" and not health.path.exists()      # the user went back by hand


def test_rollback_without_prev_or_marker_is_a_no_op(tmp_path):
    h = UpdateHealth(tmp_path / "pending.json")
    assert h.rollback() is None
    h.begin("0.0.1", "0.0.2", tmp_path / "Kelid.AppImage")
    assert h.rollback() is None and not h.path.exists()
    h.path.write_text("{garbage")
    assert h.on_start("0.0.2") == "none"


# ---- banner presenter: Update now flow ----------------------------------------------------------------------------
class View:
    def __init__(self, ok=True): self.log, self.ok = [], ok
    def show_banner(self, t, u, can, command=""): self.log.append(("banner", can))
    def show_progress(self, t): self.log.append(("progress", t))
    def show_ready(self, t): self.log.append(("ready", t))
    def show_error(self, t, r): self.log.append(("error", t, r))
    def hide_banner(self): self.log.append(("hide",))
    def confirm(self, a, b): self.log.append(("confirm",)); return self.ok


class Svc:
    current_version = "0.0.1"
    def settings(self): return UpdateSettings()
    def skip(self, v): pass


def presenter(view, inst, restarted=None, sync=True):
    def run(fn, done):                       # like QtAsync: an exception is delivered as the result
        if not sync:
            return
        try:
            res = fn()
        except Exception as exc:
            res = exc
        done(res)
    return UpdateBannerPresenter(view, Svc(), run, lambda u: None, installer=inst,
                                 restart=(restarted.append if restarted is not None else (lambda p: None)))


def test_update_now_installs_then_restart_needs_confirmation(app_dir):
    v, restarted = View(), []
    p = presenter(v, installer(app_dir), restarted)
    p.show_available(INFO, manual=True)
    assert v.log[-1] == ("banner", True)
    p.on_update_now()
    assert [e[0] for e in v.log].count("progress") >= 1 and v.log[-1][0] == "ready" and app_dir.read_bytes() == NEW
    p.on_restart()
    assert restarted == [app_dir]
    v2, r2 = View(ok=False), []
    p2 = presenter(v2, installer(app_dir), r2)
    p2.show_available(INFO, manual=True)
    p2.on_update_now()
    p2.on_restart()
    assert r2 == []                                                 # declined: no restart


def test_no_install_button_without_an_installable_target_or_package(app_dir):
    for inst, info in ((installer(None), INFO), (installer(app_dir), UpdateInfo("0.0.2", "", "u", 1)), (None, INFO)):
        v = View()
        presenter(v, inst).show_available(info, manual=True)
        assert v.log[-1] == ("banner", False)
        presenter(v, inst).on_update_now()                          # a stale click does nothing
        assert [e[0] for e in v.log] == ["banner"]


def test_failed_install_reports_and_keeps_the_old_version(app_dir):
    class Bad:
        def download(self, *a): raise DownloadError("The downloaded package does not match its signed checksum.")
    v = View()
    p = presenter(v, installer(app_dir, dl=Bad()))
    p.show_available(INFO, manual=True)
    p.on_update_now()
    assert v.log[-1][0] == "error" and "checksum" in v.log[-1][1] and "not changed" in v.log[-1][1] and v.log[-1][2] is True
    assert app_dir.read_bytes() == OLD


def test_cancel_sets_the_flag_and_blocks_a_second_start(app_dir):
    v = View()
    p = presenter(v, installer(app_dir), sync=False)
    p.show_available(INFO, manual=True)
    p.on_update_now()
    p.on_update_now()                                                # already running: ignored
    assert [e[0] for e in v.log].count("progress") == 1
    p.on_cancel()
    assert p._cancel.is_set()
    p.on_dismiss()                                                   # cannot be dismissed mid-download
    assert v.log[-1][0] == "progress"


def test_signing_tool_lists_appimage_assets(tmp_path):
    spec = importlib.util.spec_from_file_location("sign_manifest", Path(__file__).resolve().parents[1] / "packaging" / "sign_manifest.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    img = tmp_path / "Kelid-0.0.2-x86_64.AppImage"
    img.write_bytes(NEW)
    keyfile, out = tmp_path / "k.pem", tmp_path / "m.json"

    class A: pass
    a = A()
    a.out = str(keyfile)
    tool.keygen(a)
    s = A()
    s.key, s.channel, s.version, s.sequence, s.notes_url, s.notes, s.min_supported, s.days, s.out = (
        str(keyfile), "stable", "0.0.2", 1, "https://github.com/arefkebriaee/kelid/releases", "", "", 30, str(out))
    s.appimage, s.tag = [str(img)], ""
    tool.sign(s)
    from cryptography.hazmat.primitives import serialization
    pub = serialization.load_pem_private_key(keyfile.read_bytes(), password=None).public_key()
    b64 = base64.b64encode(pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    info, _ = evaluate(out.read_bytes(), verify=PinnedKeyVerifier([b64]), channel="stable", current="0.0.1",
                       settings=UpdateSettings(), now=datetime.now(timezone.utc))
    assert info.assets == (UpdateAsset(img.name, f"https://github.com/arefkebriaee/kelid/releases/download/v0.0.2/{img.name}",
                                       len(NEW), SHA),)


def test_restart_environment_drops_the_old_appimage_runtime():
    env = {"HOME": "/home/u", "PATH": "/usr/bin", "DISPLAY": ":0", "XDG_CONFIG_HOME": "/c",
           "APPDIR": "/tmp/.mount_old", "APPIMAGE": "/a/Kelid.AppImage", "ARGV0": "x", "OWD": "/o",
           "QT_PLUGIN_PATH": "/tmp/.mount_old/p", "QML2_IMPORT_PATH": "/tmp/.mount_old/q", "_MEIPASS2": "m",
           "_PYI_ARCHIVE_FILE": "/tmp/.mount_old/k", "_PYI_PARENT_PROCESS_LEVEL": "-1", "LD_LIBRARY_PATH": "/tmp/.mount_old/lib"}
    out = restart_environment(env)
    assert out == {"HOME": "/home/u", "PATH": "/usr/bin", "DISPLAY": ":0", "XDG_CONFIG_HOME": "/c"}     # nothing of the old mount left
    assert restart_environment({**env, "LD_LIBRARY_PATH_ORIG": "/mine"})["LD_LIBRARY_PATH"] == "/mine"      # the user's own value is restored
    assert "LD_LIBRARY_PATH_ORIG" not in restart_environment({**env, "LD_LIBRARY_PATH_ORIG": "/mine"})


def test_start_detached_runs_the_file_with_a_clean_environment(tmp_path):
    import time
    marker = tmp_path / "out.txt"
    f = tmp_path / "x.AppImage"
    f.write_text(f"#!/bin/sh\necho \"$APPDIR|$QT_PLUGIN_PATH|$KEEP\" > {marker}\n")
    f.chmod(0o755)
    start_detached(f, {"PATH": "/usr/bin:/bin", "APPDIR": "/old", "QT_PLUGIN_PATH": "/old/p", "KEEP": "yes"})
    for _ in range(50):
        if marker.exists() and marker.read_text():
            break
        time.sleep(0.1)
    assert marker.read_text().strip() == "||yes"
