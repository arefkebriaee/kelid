"""EditDialogPresenter with fakes: every branch of the create / save workflow (R2-B). No Qt, no server."""
from concurrent.futures import Future

import pytest

from kelid.domain import write_results as wr
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import SaveString, SetString
from kelid.ui.edit_dialog_presenter import EditDialogPresenter
from kelid.ui.edit_targets import EditRequest


class V:
    def __init__(self):
        self.text = ""; self.key = ""; self.ttl = ""; self.mode = None; self.error = ""; self.save = None
        self.closed = None; self.check = False; self.busy = False; self.info = ""; self.text_ok = True; self.rewrite = None
    def set_mode_options(self, ok, reason): self.text_ok = ok
    def set_mode(self, m): self.mode = m
    def set_format_visible(self, v): self.format = v
    def replace_text(self, t): self.text = t
    def set_title(self, *a): self.title = a
    def set_text(self, t): self.text = t if self.rewrite is None else self.rewrite(t)
    def get_text(self): return self.text
    def get_key_text(self): return self.key
    def get_ttl_text(self): return self.ttl
    def set_ttl_visible(self, v): pass
    def set_field_visible(self, v): self.field_visible = v
    def get_field_text(self): return getattr(self, "field", "")
    def set_type_options(self, types): self.types = types
    def get_type(self): return "string"
    def set_info(self, t): self.info = t
    def show_error(self, t): self.error = t
    def set_save_enabled(self, e): self.save = e
    def set_busy(self, b): self.busy = b
    def set_check_visible(self, v): self.check = v
    def close_dialog(self, a): self.closed = a


class S:
    def __init__(self, *results):
        self.results = list(results); self.cmds = []; self.verified = []; self.verdict = "matches_new"
    def write(self, cmd):
        self.cmds.append(cmd); f = Future(); f.set_result(self.results.pop(0)); return f
    def verify(self, op):
        self.verified.append(op); f = Future(); f.set_result(self.verdict); return f


def mk(session, key=b"k", loaded=b"old", env="dev", confirm=True, conflict="cancel"):
    v, specs, conflicts, done = V(), [], [], []
    prof = ConnectionProfile(name="srv", env=env)

    def ask(spec, ok):
        specs.append(spec)
        if confirm:
            ok()

    def ask_conflict(spec, cb):
        conflicts.append(spec); cb(conflict)
    req = EditRequest("create") if key is None else EditRequest("string", key, None, loaded)
    p = EditDialogPresenter(v, session, lambda f, cb: cb(f.result()), prof, ask, ask_conflict, req,
                            lambda kind, k: done.append((kind, k)))
    p.on_opened()
    return p, v, specs, conflicts, done


def test_opens_in_text_mode_and_save_needs_a_change():
    p, v, *_ = mk(S())
    assert v.mode == "text" and v.text == "old" and v.save is False and v.info == "No changes"
    v.text = "new"; p.on_text_changed()
    assert v.save is True and "3 → 3 bytes" in v.info


@pytest.mark.parametrize("loaded", [b"\xff\xfe", b"a\x00b", b"a\r\nb", "a b".encode()])
def test_values_a_text_box_could_rewrite_open_in_the_raw_editor(loaded):
    p, v, *_ = mk(S(), loaded=loaded)
    assert v.mode == "raw" and v.text_ok is False


def test_a_widget_that_rewrites_the_text_forces_raw_mode():
    s = S()
    v = V(); v.rewrite = lambda t: t.replace("é", "e")                    # the widget changes a character
    prof = ConnectionProfile(name="srv")
    p = EditDialogPresenter(v, s, lambda f, cb: cb(f.result()), prof, lambda *a: None, lambda *a: None,
                            EditRequest("string", b"k", None, "é".encode()), lambda *a: None)
    p.on_opened()
    assert v.mode == "raw" and v.text == "\\xc3\\xa9"                      # ASCII escapes: nothing to rewrite


def test_raw_editor_edits_exact_bytes_and_reports_bad_escapes():
    p, v, specs, *_ = mk(S(wr.Applied(1)), loaded=b"a\xffb")
    assert v.mode == "raw" and v.text == "a\\xffb"
    v.text = "a\\xfe\\x00b"; p.on_text_changed(); p.on_save()
    assert specs[0].commands and p._pending == SaveString(b"k", b"a\xffb", b"a\xfe\x00b")
    v.text = "bad\\"; p.on_text_changed()
    assert "Dangling" in v.error and v.save is False


def test_save_applies_after_review_and_tells_the_owner():
    s = S(wr.Applied(1))
    p, v, specs, _, done = mk(s)
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert s.cmds == [SaveString(b"k", b"old", b"new")]
    assert "KEEPTTL" in " ".join(specs[0].commands) and "-old" in " ".join(specs[0].commands)
    assert specs[0].expected is None and v.closed is True and done == [("saved", b"k")]


def test_prod_review_needs_the_typed_profile_name():
    p, v, specs, *_ = mk(S(wr.Applied(1)), env="prod")
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert specs[0].expected == "srv"


def test_declined_review_sends_nothing():
    s = S()
    p, v, specs, _, done = mk(s, confirm=False)
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert s.cmds == [] and done == [] and v.closed is None


def test_conflict_reload_discards_and_overwrite_compares_against_the_current_value():
    s = S(wr.Conflict(1, b"theirs"), wr.Applied(2))
    p, v, specs, conflicts, done = mk(s, conflict="overwrite")
    v.text = "mine"; p.on_text_changed(); p.on_save()
    assert conflicts[0].loaded == b"old" and conflicts[0].current == b"theirs" and conflicts[0].mine == b"mine"
    assert s.cmds[1] == SaveString(b"k", b"theirs", b"mine") and len(specs) == 2     # previewed again, then sent
    assert done == [("saved", b"k")]
    s2 = S(wr.Conflict(1, b"theirs"))
    p, v, specs, conflicts, done = mk(s2, conflict="reload")
    v.text = "mine"; p.on_text_changed(); p.on_save()
    assert done == [("reload", b"k")] and v.closed is False and len(s2.cmds) == 1
    s3 = S(wr.Conflict(1, b"theirs"))
    p, v, specs, conflicts, done = mk(s3, conflict="cancel")
    v.text = "mine"; p.on_text_changed(); p.on_save()
    assert done == [] and v.closed is None and v.text == "mine"                    # back to editing, edit kept


def test_missing_key_offers_recreate_and_writes_nothing_until_confirmed():
    s = S(wr.Missing(1), wr.Applied(2))
    p, v, specs, _, done = mk(s)
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert specs[1].ok_label == "Re-create" and s.cmds[1] == SetString(b"k", b"new", "create", None)
    s2 = S(wr.Missing(1))
    p, v, specs, _, done = mk(s2)
    v.text = "new"
    p._confirm = lambda spec, ok: specs.append(spec) if spec.ok_label == "Re-create" else ok()   # user discards
    p.on_text_changed(); p.on_save()
    assert len(s2.cmds) == 1 and done == []


def test_wrong_type_rejected_not_sent_and_unknown_outcome_messages():
    p, v, *_ = mk(S(wr.WrongType(1, "hash")))
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert "now a hash" in v.error and v.save is False
    p, v, *_ = mk(S(wr.Rejected(1, "OOM", "OOM")))
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert "out of memory" in v.error
    p, v, *_ = mk(S(wr.Rejected(1, "NOPERM", "x")))
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert "ACL" in v.error
    p, v, *_ = mk(S(wr.NotSent(1, "read-only")))
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert "Nothing was written" in v.error


def test_unknown_outcome_never_resends_and_check_now_reports():
    for verdict, closed, text in (("matches_new", True, ""), ("matches_old", None, "not applied"),
                                  ("different", None, "different")):
        s = S(wr.OutcomeUnknown(5, 1, "lost"))
        s.verdict = verdict
        p, v, specs, _, done = mk(s)
        v.text = "new"; p.on_text_changed(); p.on_save()
        assert v.check is True and "not be sent again" in v.error and len(s.cmds) == 1
        p.on_check()
        assert s.verified == [5] and len(s.cmds) == 1 and v.closed is closed and text in v.error + ("" if closed else "")
        assert (done == [("saved", b"k")]) == (verdict == "matches_new")


def test_create_validates_name_and_ttl_and_never_overwrites_without_confirmation():
    s = S(wr.Exists(1), wr.Applied(2))
    p, v, specs, _, done = mk(s, key=None, loaded=None)
    assert v.save is False
    v.key = "user:\\x00"; v.text = "val"; v.ttl = "abc"; p.on_text_changed()
    assert v.save is False and "TTL" in v.error
    v.ttl = "90"; p.on_text_changed()
    assert v.save is True
    p.on_save()
    assert s.cmds[0] == SetString(b"user:\x00", b"val", "create", 90_000)
    assert specs[1].destructive and specs[1].ok_label == "Overwrite"
    assert s.cmds[1] == SetString(b"user:\x00", b"val", "overwrite", 90_000)          # only after the confirmation
    assert done == [("created", b"user:\x00")]


def test_create_refuses_overwrite_when_declined():
    s = S(wr.Exists(1))
    v, specs, done = V(), [], []
    prof = ConnectionProfile(name="srv")

    def ask(spec, ok):
        specs.append(spec)
        if spec.title != "Key already exists":
            ok()
    p = EditDialogPresenter(v, s, lambda f, cb: cb(f.result()), prof, ask, lambda *a: None, EditRequest("create"),
                            lambda *a: done.append(a))
    p.on_opened()
    v.key = "k"; v.text = "x"; p.on_text_changed(); p.on_save()
    assert len(s.cmds) == 1 and done == []


def test_empty_name_blocks_create():
    p, v, *_ = mk(S(), key=None, loaded=None)
    v.key = ""; v.text = "x"; p.on_text_changed()
    assert v.save is False and "key name" in v.error


def test_format_reindents_without_writing_and_only_the_text_mode_offers_it():
    session = S()
    p, v, *_ = mk(session, loaded=b'{"a":"\\u06a9","n":1.10}')
    assert v.format and v.text == '{"a":"\\u06a9","n":1.10}' and v.save is False   # nothing is reformatted on open
    p.on_format()
    assert v.text == '{\n  "a": "\\u06a9",\n  "n": 1.10\n}' and v.save is True and not session.cmds
    p.on_mode_changed("raw")
    assert v.format is False


def test_format_refuses_text_that_is_not_json():
    p, v, _, _, _ = mk(S(), loaded=b"{oops")
    p.on_format()
    assert v.text == "{oops" and "not valid JSON" in v.error and v.save is False
