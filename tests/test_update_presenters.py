"""Presenters of the update banner and the Updates dialog (no Qt)."""
from kelid.domain.update_check import UpdateInfo, UpdateResult, UpdateSettings
from kelid.ui.update_banner_presenter import UpdateBannerPresenter
from kelid.ui.update_dialog_presenter import UpdateDialogPresenter

INFO = UpdateInfo("0.9.0", "notes", "https://github.com/arefkebriaee/kelid/releases/tag/v0.9.0", 5)


class Svc:
    configured = True
    current_version = "0.0.1"

    def __init__(self, result=None, due=True, **s):
        self.result, self.due, self.s = result, due, UpdateSettings(**s)
        self.checks, self.recorded, self.skipped = [], [], []

    def settings(self): return self.s
    def is_due(self): return self.due
    def check(self, manual): self.checks.append(manual); return self.result
    def record(self, r): self.recorded.append(r)
    def skip(self, v): self.skipped.append(v)
    def set_enabled(self, e): self.s = UpdateSettings(**{**self.s.__dict__, "enabled": e})
    def set_channel(self, c): self.s = UpdateSettings(**{**self.s.__dict__, "channel": c})


def sync(fn, done): done(fn())


class BannerView:
    def __init__(self): self.shown, self.hidden = [], 0
    def show_banner(self, text, urgent, can_install, command=""):
        self.shown.append((text, urgent))
        self.command = command
    def copy_command(self, command): self.copied = command
    def hide_banner(self): self.hidden += 1


class DialogView:
    def __init__(self, answer=True): self.answer, self.status, self.busy, self.settings, self.asked = answer, [], [], [], 0
    def show_settings(self, e, c, can): self.settings.append((e, c, can))
    def show_status(self, t): self.status.append(t)
    def show_disclosure(self, t): self.disclosure = t
    def set_busy(self, b): self.busy.append(b)
    def confirm(self, title, text): self.asked += 1; return self.answer


def test_startup_does_nothing_when_not_due():
    svc, view = Svc(due=False), BannerView()
    UpdateBannerPresenter(view, svc, sync, lambda u: None).on_startup()
    assert svc.checks == [] and view.shown == []


def test_startup_check_shows_the_banner_and_records():
    svc, view = Svc(UpdateResult("available", INFO, sequence=5)), BannerView()
    UpdateBannerPresenter(view, svc, sync, lambda u: None).on_startup()
    assert svc.checks == [False] and len(svc.recorded) == 1
    assert "0.9.0" in view.shown[0][0] and "0.0.1" in view.shown[0][0]


def test_failed_or_current_check_shows_nothing():
    for r in (UpdateResult("failed", reason="x"), UpdateResult("up_to_date", sequence=1)):
        view = BannerView()
        UpdateBannerPresenter(view, Svc(r), sync, lambda u: None).on_startup()
        assert view.shown == []


def test_worker_crash_is_ignored():
    view = BannerView()
    p = UpdateBannerPresenter(view, Svc(), lambda fn, done: done(RuntimeError("boom")), lambda u: None)
    p.on_startup()
    assert view.shown == []


def test_skipped_version_stays_hidden_unless_asked():
    svc, view = Svc(skipped_version="0.9.0"), BannerView()
    p = UpdateBannerPresenter(view, svc, sync, lambda u: None)
    p.show_available(INFO, manual=False)
    assert view.shown == []
    p.show_available(INFO, manual=True)
    assert len(view.shown) == 1


def test_banner_buttons():
    opened, svc, view = [], Svc(), BannerView()
    p = UpdateBannerPresenter(view, svc, sync, opened.append)
    p.on_release_notes()
    assert opened == []                                  # nothing to open before a notice
    p.show_available(INFO, manual=True)
    p.on_release_notes()
    assert opened == [INFO.notes_url]
    p.on_skip()
    assert svc.skipped == ["0.9.0"] and view.hidden >= 1


def test_dialog_shows_state_and_disclosure():
    svc, view = Svc(last_check=0.0), DialogView()
    UpdateDialogPresenter(view, svc, sync, lambda i, m: None).on_opened()
    assert view.settings == [(False, "stable", True)] and "IP address" in view.disclosure and "never" in view.status[0] and "Kelid 0.0.1" in view.status[0]


def test_dialog_unconfigured_build_is_disabled():
    svc, view = Svc(), DialogView()
    svc.configured = False
    UpdateDialogPresenter(view, svc, sync, lambda i, m: None).on_opened()
    assert view.settings[0][2] is False and "no update keys" in view.status[0] and "saved" in view.status[0] and "Kelid 0.0.1" in view.status[0]


def test_opt_in_toggle_and_beta_confirmation():
    svc, view = Svc(), DialogView(answer=False)
    p = UpdateDialogPresenter(view, svc, sync, lambda i, m: None)
    p.on_enabled_changed(True)
    assert svc.s.enabled is True
    p.on_channel_changed("beta")
    assert view.asked == 1 and svc.s.channel == "stable" and view.settings[-1][1] == "stable"   # declined: reverted
    view.answer = True
    p.on_channel_changed("beta")
    assert svc.s.channel == "beta"
    p.on_channel_changed("stable")
    assert svc.s.channel == "stable" and view.asked == 2        # leaving beta needs no warning


def test_check_now_reports_each_outcome():
    got = []
    for r, text in ((UpdateResult("up_to_date"), "up to date"), (UpdateResult("failed", reason="no keys"), "no keys"),
                    (UpdateResult("available", INFO, sequence=5), "0.9.0 is available")):
        svc, view = Svc(r), DialogView()
        UpdateDialogPresenter(view, svc, sync, lambda i, m: got.append((i, m))).on_check_now()
        assert svc.checks == [True] and view.busy == [True, False] and text in view.status[-1] and len(svc.recorded) == 1
    assert got == [(INFO, True)]


def test_deb_install_banner_points_to_apt_not_to_a_download():
    view = BannerView()
    UpdateBannerPresenter(view, Svc(), sync, lambda u: None, deb_install=True).show_available(INFO, manual=True)
    assert "apt" in view.shown[-1][0]
    plain = BannerView()
    UpdateBannerPresenter(plain, Svc(), sync, lambda u: None).show_available(INFO, manual=True)
    assert "apt" not in plain.shown[-1][0]


def test_deb_install_offers_the_apt_command_to_copy():
    view = BannerView()
    p = UpdateBannerPresenter(view, Svc(), sync, lambda u: None, deb_install=True)
    p.show_available(INFO, manual=True)
    assert view.command == "sudo apt update && sudo apt install --only-upgrade kelid"
    p.on_copy_command()
    assert view.copied == view.command


def test_other_installs_get_no_apt_command():
    view = BannerView()
    p = UpdateBannerPresenter(view, Svc(), sync, lambda u: None)
    p.show_available(INFO, manual=True)
    p.on_copy_command()
    assert view.command == "" and not hasattr(view, "copied")


def test_detect_deb_install_only_matches_the_opt_folder(tmp_path):
    from kelid.services.update_install import detect_deb_install
    assert detect_deb_install("/opt/kelid/kelid") is True
    assert detect_deb_install(str(tmp_path / "python")) is False
    assert detect_deb_install("/usr/bin/python3") is False
