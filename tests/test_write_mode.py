"""Write-mode toggle and the confirm dialog (SAFE-002, -004, -005, -012). Fakes only: no server, no Qt."""
from concurrent.futures import Future

from kelid.domain.profile import ConnectionProfile
from kelid.ui.browser_presenter import IDLE_REVERT_S, BrowserPresenter
from kelid.ui.confirm_dialog_presenter import ConfirmDialogPresenter, ConfirmSpec


class FakeView:
    def __init__(self): self.calls = []; self.typed_prompt = None; self.ok = None; self.closed = None; self.content = None
    def __getattr__(self, name):
        def f(*a, **k): self.calls.append((name, a))
        return f
    def set_content(self, *a): self.content = a
    def set_typed_prompt(self, p): self.typed_prompt = p
    def set_ok_enabled(self, e): self.ok = e
    def close_dialog(self, accepted): self.closed = accepted


def test_confirm_dialog_plain_enables_ok_at_once():
    v, hits = FakeView(), []
    p = ConfirmDialogPresenter(v, ConfirmSpec("t", "b", ("SET \"k\" \"v\"",), None, "Go"), lambda: hits.append(1))
    p.on_opened()
    assert v.ok is True and v.typed_prompt == "" and v.content[2] == ['SET "k" "v"']
    p.on_ok()
    assert v.closed is True and hits == [1]


def test_confirm_dialog_typed_needs_the_exact_text():
    v, hits = FakeView(), []
    p = ConfirmDialogPresenter(v, ConfirmSpec("t", "b", expected="kelid-prod"), lambda: hits.append(1))
    p.on_opened()
    assert v.ok is False and "kelid-prod" in v.typed_prompt
    for wrong in ("", "kelid", "Kelid-Prod", "kelid-prod "):
        p.on_typed(wrong)
        assert v.ok is False
        p.on_ok(wrong)
        assert hits == [] and v.closed is None            # even a forced click does nothing
    p.on_typed("kelid-prod")
    assert v.ok is True
    p.on_ok("kelid-prod")
    assert hits == [1] and v.closed is True


def test_cancel_does_not_confirm():
    v, hits = FakeView(), []
    p = ConfirmDialogPresenter(v, ConfirmSpec("t", "b"), lambda: hits.append(1))
    p.on_cancel()
    assert v.closed is False and hits == []


class FakeSession:
    def __init__(self): self.calls = []
    def set_write_enabled(self, on, typed=None):
        self.calls.append((on, typed))
        f = Future(); f.set_result(on); return f
    def subscribe_state(self, cb): pass


class Sched:
    def __init__(self): self.jobs = []
    def post_delayed(self, ms, fn): self.jobs.append((ms, fn))


def mk(env, confirm_ok=True):
    asked = []

    def confirm(spec, on_accepted):
        asked.append(spec)
        if confirm_ok:
            on_accepted()
    v, s, sc = FakeView(), FakeSession(), Sched()
    from kelid.ui.value_panel_presenter import ValuePanelPresenter
    watch = lambda fut, cb: cb(fut.result())
    p = BrowserPresenter(v, s, watch, ConnectionProfile(name="kelid-prod" if env == "prod" else "dev", env=env),
                         None, ValuePanelPresenter(v, s, watch), None, sc, confirm=confirm)
    return p, v, s, sc, asked


def test_non_prod_enables_with_a_plain_confirmation():
    p, v, s, sc, asked = mk("dev")
    p.on_toggle_write()
    assert asked[0].expected is None and s.calls == [(True, None)]
    assert ("set_write_state", (True, True)) in v.calls and sc.jobs == []


def test_prod_needs_the_typed_name_and_reverts_after_15_idle_minutes():
    p, v, s, sc, asked = mk("prod")
    p.on_toggle_write()
    assert asked[0].expected == "kelid-prod" and s.calls == [(True, "kelid-prod")]
    assert sc.jobs[-1][0] == IDLE_REVERT_S * 1000
    first = sc.jobs[-1][1]
    p.touch_write_activity()                               # activity re-arms; the older timer becomes a no-op
    first()
    assert s.calls == [(True, "kelid-prod")]
    sc.jobs[-1][1]()
    assert s.calls[-1] == (False, None) and ("set_write_state", (False, True)) in v.calls


def test_declined_confirmation_changes_nothing():
    p, v, s, sc, asked = mk("prod", confirm_ok=False)
    p.on_toggle_write()
    assert s.calls == [] and sc.jobs == []


def test_toggle_off_needs_no_confirmation():
    p, v, s, sc, asked = mk("dev")
    p.on_toggle_write()
    p.on_toggle_write()
    assert len(asked) == 1 and s.calls[-1] == (False, None)
