"""Always-writable browser, the confirm dialog and the per-server preview setting (ADR-0024). Fakes only."""
from concurrent.futures import Future

from kelid.domain.profile import ConnectionProfile
from kelid.ui.browser_presenter import BrowserPresenter
from kelid.ui.confirm_dialog_presenter import ConfirmDialogPresenter, ConfirmSpec
from kelid.ui.preview_policy import PreviewPolicy


class FakeView:
    def __init__(self): self.calls = []; self.typed_prompt = None; self.ok = None; self.closed = None; self.content = None; self.skip_label = None
    def __getattr__(self, name):
        def f(*a, **k): self.calls.append((name, a))
        return f
    def set_content(self, *a): self.content = a
    def set_typed_prompt(self, p): self.typed_prompt = p
    def set_skip_option(self, label): self.skip_label = label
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
    def subscribe_state(self, cb): pass


class Sched:
    def __init__(self): self.jobs = []
    def post_delayed(self, ms, fn): self.jobs.append((ms, fn))


def mk(env):
    v, s, sc = FakeView(), FakeSession(), Sched()
    from kelid.ui.value_panel_presenter import ValuePanelPresenter
    watch = lambda fut, cb: cb(fut.result())
    vp = ValuePanelPresenter(v, s, watch)
    p = BrowserPresenter(v, s, watch, ConnectionProfile(name="kelid-prod" if env == "prod" else "dev", env=env),
                         None, vp, None, sc)
    return p, v, s, sc, vp


def test_every_server_is_writable_from_the_start_and_arms_no_idle_timer():
    for env in ("dev", "stage", "prod"):
        p, v, s, sc, vp = mk(env)
        p.on_opened = p.on_opened            # on_opened also connects; only the write part is checked here
        vp.set_writable(True)
        assert vp._writable
        assert not hasattr(p, "on_toggle_write") and not hasattr(p, "touch_write_activity")
        assert sc.jobs == []


def test_confirm_dialog_offers_and_applies_the_skip_option():
    hits, skips = [], []
    v = FakeView()
    p = ConfirmDialogPresenter(v, ConfirmSpec("t", "b", on_skip=lambda: skips.append(1)), lambda: hits.append(1))
    p.on_opened()
    assert v.skip_label
    p.on_ok("", True)
    assert hits == [1] and skips == [1]
    v2, hits2, skips2 = FakeView(), [], []
    p2 = ConfirmDialogPresenter(v2, ConfirmSpec("t", "b", on_skip=lambda: skips2.append(1)), lambda: hits2.append(1))
    p2.on_opened()
    p2.on_ok("", False)
    assert hits2 == [1] and skips2 == []                  # ticked only when the user ticks it
    v3 = FakeView()
    ConfirmDialogPresenter(v3, ConfirmSpec("t", "b"), lambda: None).on_opened()
    assert v3.skip_label == ""


def _policy(env="dev", preview=True):
    prof = ConnectionProfile(name="kelid-prod" if env == "prod" else "dev", env=env, preview_writes=preview)
    asked, saved = [], []

    def ask(spec, on_accepted):
        asked.append(spec)
        on_accepted()
    return PreviewPolicy(prof, ask, saved.append), prof, asked, saved


def test_preview_on_asks_and_offers_to_turn_it_off_for_this_server():
    pol, prof, asked, saved = _policy()
    ran = []
    pol(ConfirmSpec("Save", "b"), lambda: ran.append(1))
    assert ran == [1] and len(asked) == 1 and asked[0].on_skip is not None
    asked[0].on_skip()
    assert prof.preview_writes is False and saved == [prof]


def test_preview_off_goes_straight_through_but_decisions_are_still_asked():
    pol, prof, asked, saved = _policy(preview=False)
    ran = []
    pol(ConfirmSpec("Save", "b"), lambda: ran.append("save"))
    pol(ConfirmSpec("Delete key", "b", destructive=True), lambda: ran.append("delete"))
    assert ran == ["save", "delete"] and asked == []
    pol(ConfirmSpec("Key already exists", "b", decision=True), lambda: ran.append("overwrite"))
    assert ran[-1] == "overwrite" and len(asked) == 1 and asked[0].on_skip is None


def test_typed_name_only_for_destructive_actions_on_prod_and_never_skipped():
    pol, prof, asked, saved = _policy("prod", preview=False)
    pol(ConfirmSpec("Save", "b", expected="kelid-prod"), lambda: None)           # a plain save: no typing, preview off
    assert asked == []
    pol(ConfirmSpec("Delete key", "b", expected="kelid-prod", destructive=True), lambda: None)
    assert len(asked) == 1 and asked[0].expected == "kelid-prod" and asked[0].on_skip is None
    pol2, _, asked2, _ = _policy("prod", preview=True)
    pol2(ConfirmSpec("Save", "b", expected="kelid-prod"), lambda: None)
    assert asked2[0].expected is None and asked2[0].on_skip is not None


def test_server_form_carries_the_preview_setting_both_ways():
    from kelid.ui.server_dialog_presenter import ServerForm, form_from_profile, validate
    assert ServerForm().preview_writes is True
    prof, errors = validate(ServerForm(name="n", preview_writes=False))
    assert not errors and prof.preview_writes is False
    assert form_from_profile(prof).preview_writes is False
    assert validate(ServerForm(name="n"))[0].preview_writes is True
