"""R2-C UI logic with fakes: value-panel row selection and hash actions, the hash targets of the edit dialog,
the field-delete flow and create-hash. No Qt, no server."""
from concurrent.futures import Future

import pytest

from kelid.domain import write_results as wr
from kelid.domain.paging import Page
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import CreateHash, HashDelField, HashSetField, SetString
from kelid.services.session import ValueHead
from kelid.ui.edit_dialog_presenter import EditDialogPresenter
from kelid.ui.edit_targets import EditRequest
from kelid.ui.field_delete_flow import FieldDeleteFlow
from kelid.ui.value_panel_presenter import ValuePanelPresenter
from test_edit_presenter import V, S, mk as mk_edit   # noqa: F401
from test_value_panel import Panel, Sess, immediate


def open_hash(rows, total=None, writable=True):
    s, v = Sess(), Panel()
    hits = []
    p = ValuePanelPresenter(v, s, immediate)
    p.set_edit_host(lambda req: hits.append(req))
    p.set_writable(writable)
    p.open(b"h"); s.ok(ValueHead(b"h", "hash", -1, total or len(rows)))
    s.ok(Page(rows, 0, total or len(rows)))
    return p, v, s, hits


ROWS = [[b"a", b"1"], [b"b", b"two"], [b"c", "سلام".encode()]]


def test_hash_actions_follow_write_mode_and_selection():
    p, v, s, hits = open_hash(ROWS, writable=False)
    assert v.last("set_collection_actions")[0] is False and v.last("set_edit_state")[0] is False
    p.set_writable(True)
    assert v.last("set_collection_actions") == (True, True, False, "", "field")          # add ok, delete needs a selection
    ed = v.last("set_edit_state")
    assert ed[0] is True and ed[1] is False and "Select a row" in ed[2]
    p.on_row_selected(1)
    assert v.last("set_collection_actions")[:3] == (True, True, True) and v.last("set_edit_state")[1] is True
    p.on_edit()
    p.on_delete_field()
    p.on_add_field()
    assert hits == [EditRequest("hash_field", b"h", b"b", b"two"), EditRequest("hash_delete", b"h", b"b", b"two", 3),
                    EditRequest("hash_add", b"h")]
    p.on_row_selected(None)
    assert v.last("set_collection_actions")[2] is False
    p.on_delete_field()
    assert len(hits) == 3


def test_selection_maps_through_the_filter_and_resets_on_a_new_render():
    p, v, s, hits = open_hash(ROWS)
    p.on_filter_changed("two")                                                   # one match: display row 0 is row index 1
    p.on_row_selected(0)
    p.on_edit()
    assert hits[-1] == EditRequest("hash_field", b"h", b"b", b"two")
    p.on_filter_changed("")
    assert v.last("set_collection_actions")[2] is False                          # a render drops the selection
    p.on_edit()
    assert len(hits) == 1


def test_strings_still_edit_and_other_types_do_not():
    s, v = Sess(), Panel()
    hits = []
    p = ValuePanelPresenter(v, s, immediate)
    p.set_edit_host(hits.append); p.set_writable(True)
    p.open(b"k"); s.ok(ValueHead(b"k", "string", -1, 3)); s.ok(b"abc")
    p.on_edit()
    assert hits == [EditRequest("string", b"k", None, b"abc")] and v.last("set_collection_actions")[0] is False
    p.open(b"l"); s.ok(ValueHead(b"l", "list", -1, 1)); s.ok(Page([[b"0", b"x"]], 0, 1))
    assert v.last("set_edit_state")[0] is False
    p.on_edit(); p.on_add_field()
    assert len(hits) == 1


def test_oversized_cell_blocks_the_field_edit(monkeypatch):
    import kelid.ui.value_panel_presenter as m
    monkeypatch.setattr(m, "MAX_EDIT_CELL", 3)
    p, v, s, hits = open_hash([[b"f", b"toolong"]])
    p.on_row_selected(0)
    assert v.last("set_edit_state")[1] is False and "too large" in v.last("set_edit_state")[2]


# ---- the edit dialog on hash targets --------------------------------------------------------------------
def mk(session, req, env="dev", confirm=True, conflict="cancel"):
    v, specs, conflicts, done = V(), [], [], []

    def ask(spec, ok):
        specs.append(spec)
        if confirm:
            ok()

    def ask_conflict(spec, cb):
        conflicts.append(spec); cb(conflict)
    p = EditDialogPresenter(v, session, lambda f, cb: cb(f.result()), ConnectionProfile(name="srv", env=env), ask,
                            ask_conflict, req, lambda k, key: done.append((k, key)))
    p.on_opened()
    return p, v, specs, conflicts, done


def test_edit_hash_field_sends_a_compare_against_that_field_only():
    s = S(wr.Applied(1))
    p, v, specs, _, done = mk(s, EditRequest("hash_field", b"h", b"f", b"old"))
    assert v.title[1] == "h  ·  f" and v.field_visible is False
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert s.cmds == [HashSetField(b"h", b"f", b"old", b"new")] and done == [("saved", b"h")]
    assert "Other fields and the TTL are not touched" in " ".join(specs[0].commands)


def test_add_field_needs_a_name_and_refuses_an_existing_one_via_conflict():
    s = S(wr.Conflict(1, b"theirs"), wr.Applied(2))
    p, v, specs, conflicts, done = mk(s, EditRequest("hash_add", b"h"), conflict="overwrite")
    assert v.field_visible is True
    v.text = "val"; p.on_text_changed()
    assert v.save is False and "field name" in v.error
    v.field = "new\\x00f"; p.on_text_changed(); assert v.save is True
    p.on_save()
    assert s.cmds[0] == HashSetField(b"h", b"new\x00f", None, b"val")
    assert conflicts[0].current == b"theirs"
    assert s.cmds[1] == HashSetField(b"h", b"new\x00f", b"theirs", b"val")       # overwrite = edit of what exists now
    assert done == [("saved", b"h")]


def test_field_gone_and_key_gone_never_recreate():
    s = S(wr.FieldMissing(1))
    p, v, specs, *_ = mk(s, EditRequest("hash_field", b"h", b"f", b"old"))
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert "removed by someone else" in v.error and v.save is False and len(s.cmds) == 1
    s = S(wr.Missing(1))
    p, v, specs, *_ = mk(s, EditRequest("hash_field", b"h", b"f", b"old"))
    v.text = "new"; p.on_text_changed(); p.on_save()
    assert "no longer exists" in v.error and len(s.cmds) == 1 and len(specs) == 1       # no re-create offered


def test_create_hash_needs_key_and_field_and_never_overwrites():
    s = S(wr.Applied(1))
    p, v, specs, _, done = mk(s, EditRequest("create"))
    assert v.types == ["string", "hash", "set", "zset"] and v.field_visible is False
    p.on_type_changed("hash")
    assert v.field_visible is True
    v.key = "user:1"; v.text = "x"; v.ttl = "60"; p.on_text_changed()
    assert v.save is False and "field name" in v.error
    v.field = "name"; p.on_text_changed(); assert v.save is True
    p.on_save()
    assert s.cmds == [CreateHash(b"user:1", ((b"name", b"x"),), 60_000)] and done == [("created", b"user:1")]
    s = S(wr.Exists(1))
    p, v, specs, _, done = mk(s, EditRequest("create"))
    p.on_type_changed("hash"); v.key = "k"; v.field = "f"; v.text = "x"; p.on_text_changed(); p.on_save()
    assert "already exists" in v.error and len(s.cmds) == 1 and done == [] and len(specs) == 1   # no overwrite offered


def test_switching_back_to_string_creates_a_string():
    s = S(wr.Applied(1))
    p, v, *_ = mk(s, EditRequest("create"))
    p.on_type_changed("hash"); p.on_type_changed("string")
    v.key = "k"; v.text = "x"; p.on_text_changed(); p.on_save()
    assert s.cmds == [SetString(b"k", b"x", "create", None)]


# ---- delete flow ---------------------------------------------------------------------------------------
def flow(session, env="dev", confirm=True, total=3):
    notes, done, specs = [], [], []

    def ask(spec, ok):
        specs.append(spec)
        if confirm:
            ok()
    f = FieldDeleteFlow(session, lambda fut, cb: cb(fut.result()), ConnectionProfile(name="srv", env=env), ask,
                        notes.append, lambda k, key: done.append((k, key)))
    f.start(EditRequest("hash_delete", b"h", b"f", b"v", total))
    return notes, done, specs


def test_delete_needs_confirmation_and_warns_on_the_last_field():
    s = S(wr.Deleted(1, 2))
    notes, done, specs = flow(s)
    assert s.cmds == [HashDelField(b"h", b"f", b"v")] and specs[0].destructive and "last field" not in specs[0].body
    assert done == [("saved", b"h")] and "Deleted" in notes[0]
    s = S(wr.Deleted(1, 0))
    notes, done, specs = flow(s, total=1)
    assert "last field" in specs[0].body and done == [("key_gone", b"h")] and "key is gone" in notes[0]


def test_delete_declined_prod_typed_and_failure_paths():
    s = S()
    notes, done, specs = flow(s, confirm=False)
    assert s.cmds == [] and notes == []
    s = S(wr.Deleted(1, 1))
    notes, done, specs = flow(s, env="prod")
    assert specs[0].expected == "srv"
    for r, kind, text in ((wr.Conflict(1, b"x"), "reload", "changed"), (wr.FieldMissing(1), "reload", "already gone"),
                          (wr.Missing(1), "key_gone", "no longer exists"), (wr.WrongType(1, "set"), "reload", "now a set")):
        notes, done, specs = flow(S(r))
        assert done == [(kind, b"h")] and text in notes[0]
    for r, text in ((wr.Rejected(1, "NOPERM", "x"), "NOPERM"), (wr.NotSent(1, "read-only"), "Nothing was deleted"),
                    (wr.OutcomeUnknown(1, 1, "x"), "will not be sent again")):
        s = S(r)
        notes, done, specs = flow(s)
        assert text in notes[0] and done == [] and len(s.cmds) == 1
