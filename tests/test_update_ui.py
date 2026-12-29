"""Update banner and dialog widgets (offscreen), and the Help menu wiring."""
import pytest
from PySide6.QtWidgets import QApplication

from kelid.ui import theme
from kelid.ui.main_window_view import MainWindowView
from kelid.ui.update_banner_view import UpdateBannerView
from kelid.ui.update_dialog_view import UpdateDialogView


class P:
    def __init__(self): self.calls = []
    def __getattr__(self, n): return lambda *a: self.calls.append((n, a))


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)
    return a


def test_banner_is_hidden_until_shown_and_forwards_clicks(app):
    b, p = UpdateBannerView(), P()
    b.set_presenter(p)
    assert b.isHidden()
    b.show_banner("Kelid 0.9.0 is available", urgent=True, can_install=False)
    assert not b.isHidden() and "no longer supported" in b.label.text() and b.install.isHidden()
    b.notes.click(); b.skip.click(); b.close_btn.click()
    assert [c[0] for c in p.calls] == ["on_release_notes", "on_skip", "on_dismiss"]
    b.hide_banner()
    assert b.isHidden()


def test_banner_copies_the_update_command(app):
    b, p = UpdateBannerView(), P()
    b.set_presenter(p)
    b.show_banner("Kelid 9.9.9 is available", urgent=False, can_install=False)
    assert b.copy.isHidden()
    b.show_banner("Kelid 9.9.9 is available", urgent=False, can_install=False, command="sudo apt update")
    assert not b.copy.isHidden() and b.copy.toolTip() == "sudo apt update"
    b.copy.click()
    assert [c[0] for c in p.calls] == ["on_copy_command"]
    b.copy_command("sudo apt update")
    assert app.clipboard().text() == "sudo apt update" and b.copy.text() == "Copied"


def test_dialog_widgets_forward_events_and_do_not_echo(app):
    d, p = UpdateDialogView(), P()
    d.set_presenter(p)
    d.show_settings(False, "stable", True)
    assert p.calls == []                                    # programmatic changes are not user events
    d.enabled.setChecked(True)
    d.check_now.click()
    assert [c[0] for c in p.calls] == ["on_enabled_changed", "on_check_now"] and p.calls[0][1] == (True,)
    d.show_settings(True, "beta", False)
    assert d.enabled.isEnabled() and d.channel.isEnabled() and not d.check_now.isEnabled() and d.channel.currentText() == "beta"   # no keys: preferences stay editable
    d.set_busy(True)
    assert not d.check_now.isEnabled()


def test_help_menu_opens_updates_and_banner_sits_above_the_panels(app):
    w, p = MainWindowView(), P()
    w.set_presenter(p)
    banner = UpdateBannerView()
    w.add_banner(banner)
    assert w._body.indexOf(banner) == 0
    w.updates_action.trigger()
    assert p.calls == [("on_show_updates", ())]


def test_about_shows_the_version(app):
    from kelid.ui.main_window_presenter import MainWindowPresenter
    shown = []

    class V:
        def __getattr__(self, n): return lambda *a, **k: shown.append((n, a))
    MainWindowPresenter(V(), None, None, None, None, version="1.2.3").on_show_about()
    assert shown[0][0] == "show_about" and "Kelid 1.2.3" in shown[0][1][1]
    w = MainWindowView()
    assert "About Kelid" in [a.text().replace("&", "") for a in w.menuBar().actions()[-1].menu().actions()]
