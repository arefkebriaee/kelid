"""R2-D2 end to end with real widgets: list panel buttons, the position chooser, create list, the delete flow."""
import pytest
from PySide6.QtWidgets import QApplication

from kelid.domain.profile import ConnectionProfile
from kelid.ui import theme
from kelid.ui.edit_targets import EditRequest
from kelid.ui.field_delete_flow import FieldDeleteFlow
from test_chaos_proxy import TIMEOUT, mk_session, prefix, proxy, raw, wait_for   # noqa: F401
from test_hash_live import open_editor, sess   # noqa: F401
from test_set_zset_ui import open_panel


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)
    return a


def test_list_panel_requests_carry_index_value_and_length(app, sess, raw, prefix):
    k = prefix + b"lu:panel"
    raw.rpush(k, b"a", b"b", b"c")
    try:
        view, p, hits = open_panel(app, sess, k, 3)
        assert view.add_btn.text() == "Add element" and view.add_btn.isEnabled() and not view.edit_btn.isEnabled()
        view.add_btn.click()                                                    # nothing selected: no anchor
        view.table.selectRow(1)
        view.edit_btn.click()
        view.del_btn.click()
        view.add_btn.click()
        assert hits == [EditRequest("list_add", k, None, None, 3), EditRequest("list_edit", k, b"1", b"b", 3),
                        EditRequest("list_delete", k, b"1", b"b", 3), EditRequest("list_add", k, b"1", b"b", 3)]
    finally:
        raw.delete(k)


def test_dialog_edits_an_element_and_refuses_a_changed_list(app, sess, raw, prefix):
    k = prefix + b"lu:edit"
    raw.rpush(k, b"a", b"b")
    try:
        v, p, done = open_editor(sess, EditRequest("list_edit", k, b"1", b"b", 2))
        assert v.windowTitle() == "Edit list element" and not v.save.isEnabled()
        v.editor.setPlainText("B")
        p.on_save()
        assert raw.lrange(k, 0, -1) == [b"a", b"B"] and done == ["saved"]
        v, p, done = open_editor(sess, EditRequest("list_edit", k, b"1", b"B", 2))
        raw.lpush(k, b"z")
        v.editor.setPlainText("again")
        p.on_save()
        assert "list changed" in v.error.text() and done == [] and raw.lrange(k, 0, -1) == [b"z", b"a", b"B"]
    finally:
        raw.delete(k)


def test_dialog_adds_at_tail_head_and_next_to_the_selected_row(app, sess, raw, prefix):
    k = prefix + b"lu:add"
    raw.rpush(k, b"a", b"b")
    try:
        v, p, done = open_editor(sess, EditRequest("list_add", k, None, None, 2))
        assert [v.type_combo.itemText(i) for i in range(v.type_combo.count())] == ["tail", "head"]
        v.editor.setPlainText("t")
        p.on_save()
        v, p, done = open_editor(sess, EditRequest("list_add", k, None, None, 3))
        v.type_combo.setCurrentText("head")
        v.editor.setPlainText("h")
        p.on_save()
        assert raw.lrange(k, 0, -1) == [b"h", b"a", b"b", b"t"]
        v, p, done = open_editor(sess, EditRequest("list_add", k, b"1", b"a", 4))
        assert v.type_combo.count() == 4
        v.type_combo.setCurrentText("before selected")
        v.editor.setPlainText("X")
        p.on_save()
        assert raw.lrange(k, 0, -1) == [b"h", b"X", b"a", b"b", b"t"] and done == ["saved"]
        v, p, done = open_editor(sess, EditRequest("list_add", k, b"0", b"h", 5))
        v.type_combo.setCurrentText("after selected")
        v.editor.setPlainText("Y")
        p.on_save()
        assert raw.lrange(k, 0, -1) == [b"h", b"Y", b"X", b"a", b"b", b"t"]
    finally:
        raw.delete(k)


def test_create_list_through_the_dialog(app, sess, raw, prefix):
    k = prefix + b"lu:new"
    try:
        v, p, done = open_editor(sess, EditRequest("create"))
        v.type_combo.setCurrentText("list")
        assert not v.field_edit.isVisibleTo(v)
        v.key_edit.setText(k.decode())
        v.editor.setPlainText("first")
        p.on_save()
        assert raw.lrange(k, 0, -1) == [b"first"] and done == ["created"]
    finally:
        raw.delete(k)


def test_delete_flow_removes_exactly_the_selected_duplicate(app, sess, raw, prefix):
    k = prefix + b"lu:del"
    raw.rpush(k, b"x", b"a", b"x")
    notes, done, specs = [], [], []
    flow = FieldDeleteFlow(sess, lambda f, cb: cb(f.result(TIMEOUT)), ConnectionProfile(name="srv"),
                           lambda spec, ok: (specs.append(spec), ok()), notes.append, lambda kind, key: done.append(kind))
    try:
        flow.start(EditRequest("list_delete", k, b"2", b"x", 3))
        assert specs[0].title == "Delete list element" and raw.lrange(k, 0, -1) == [b"x", b"a"] and done == ["saved"]
        raw.lpush(k, b"z")
        flow.start(EditRequest("list_delete", k, b"0", b"x", 2))                # stale length: refused
        assert raw.lrange(k, 0, -1) == [b"z", b"x", b"a"] and done[-1] == "reload" and "changed" in notes[-1]
        raw.delete(k)
        raw.rpush(k, b"only")
        flow.start(EditRequest("list_delete", k, b"0", b"only", 1))
        assert "last element" in specs[-1].body and not raw.exists(k) and done[-1] == "key_gone"
    finally:
        raw.delete(k)
