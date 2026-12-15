"""R2-D1 end to end with real widgets: panel buttons per type, the edit dialog, the delete flow. Port 6391 only."""
import pytest
from PySide6.QtWidgets import QApplication

from kelid.domain.profile import ConnectionProfile
from kelid.ui import theme
from kelid.ui.edit_targets import EditRequest
from kelid.ui.field_delete_flow import FieldDeleteFlow
from kelid.ui.value_panel_presenter import ValuePanelPresenter
from kelid.ui.value_panel_view import ValuePanelView
from test_chaos_proxy import TIMEOUT, mk_session, prefix, proxy, raw, wait_for   # noqa: F401
from test_hash_live import open_editor, pump, sess   # noqa: F401


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)
    return a


def open_panel(app, sess, k, rows):
    from kelid.ui.qt_async import QtWatch
    hits = []
    view = ValuePanelView()
    p = ValuePanelPresenter(view, sess, QtWatch())
    view.set_presenter(p)
    p.set_edit_host(hits.append)
    p.set_writable(True)
    view.show()
    p.open(k)
    pump(app, lambda: view.table.rowCount() == rows, "rows")
    return view, p, hits


def test_set_panel_has_add_and_delete_but_no_edit(app, sess, raw, prefix):
    k = prefix + b"su:set"
    raw.sadd(k, b"a", b"b")
    try:
        view, p, hits = open_panel(app, sess, k, 2)
        assert view.add_btn.isVisible() and view.add_btn.text() == "Add member" and view.add_btn.isEnabled()
        assert not view.edit_btn.isVisible() or not view.edit_btn.isEnabled()
        assert not view.del_btn.isEnabled()
        view.table.selectRow(0)
        assert view.del_btn.isEnabled()
        name = view.table.item(0, 0).text().encode()
        view.del_btn.click()
        view.add_btn.click()
        assert hits == [EditRequest("set_delete", k, name, None, 2), EditRequest("set_add", k)]
    finally:
        raw.delete(k)


def test_zset_panel_requests_carry_the_score(app, sess, raw, prefix):
    k = prefix + b"su:zset"
    raw.zadd(k, {b"a": 1.5, b"b": 2})
    try:
        view, p, hits = open_panel(app, sess, k, 2)
        assert view.edit_btn.isVisible() and not view.edit_btn.isEnabled()
        view.table.selectRow(0)
        assert view.edit_btn.isEnabled()
        view.edit_btn.click()
        view.del_btn.click()
        view.add_btn.click()
        assert hits == [EditRequest("zset_score", k, b"a", b"1.5"), EditRequest("zset_delete", k, b"a", b"1.5", 2),
                        EditRequest("zset_add", k)]
    finally:
        raw.delete(k)


def test_dialog_adds_a_set_member_and_creates_set_and_zset(app, sess, raw, prefix):
    k, kz = prefix + b"su:new-set", prefix + b"su:new-zset"
    try:
        v, p, done = open_editor(sess, EditRequest("set_add", k))
        raw.sadd(k, b"x")
        v.editor.setPlainText("y")
        p.on_save()
        assert raw.smembers(k) == {b"x", b"y"} and done == ["saved"]
        v, p, done = open_editor(sess, EditRequest("set_add", k))
        v.editor.setPlainText("y")
        p.on_save()
        assert "already in the set" in v.error.text() and done == []
        raw.delete(k)

        v, p, done = open_editor(sess, EditRequest("create"))
        v.type_combo.setCurrentText("set")
        assert not v.field_edit.isVisibleTo(v)
        v.key_edit.setText(k.decode())
        v.editor.setPlainText("m1")
        assert v.save.isEnabled()
        p.on_save()
        assert raw.smembers(k) == {b"m1"} and done == ["created"]

        v, p, done = open_editor(sess, EditRequest("create"))
        v.type_combo.setCurrentText("zset")
        assert v.field_edit.isVisibleTo(v)
        v.key_edit.setText(kz.decode())
        v.field_edit.setText("who")
        v.editor.setPlainText("abc")
        assert not v.save.isEnabled() and "number" in v.error.text()
        v.editor.setPlainText("4.5")
        assert v.save.isEnabled()
        p.on_save()
        assert raw.zrange(kz, 0, -1, withscores=True) == [(b"who", 4.5)] and done == ["created"]
    finally:
        raw.delete(k, kz)


def test_dialog_edits_a_score_and_rejects_nan(app, sess, raw, prefix):
    k = prefix + b"su:score"
    raw.zadd(k, {b"m": 1.5})
    try:
        v, p, done = open_editor(sess, EditRequest("zset_score", k, b"m", b"1.5"))
        assert v.windowTitle() == "Edit member score" and not v.save.isEnabled()
        v.editor.setPlainText("nan")
        assert not v.save.isEnabled()
        v.editor.setPlainText("2.25")
        assert v.save.isEnabled()
        p.on_save()
        assert raw.zscore(k, b"m") == 2.25 and done == ["saved"]
        v, p, done = open_editor(sess, EditRequest("zset_add", k))
        v.field_edit.setText("m")
        v.editor.setPlainText("9")
        p.on_save()                                         # exists: a conflict, offered as a score edit (cancelled here)
        assert raw.zscore(k, b"m") == 2.25 and done == []
    finally:
        raw.delete(k)


def test_delete_flow_for_set_and_zset(app, sess, raw, prefix):
    ks, kz = prefix + b"su:ds", prefix + b"su:dz"
    raw.sadd(ks, b"only")
    raw.zadd(kz, {b"a": 1, b"b": 2})
    notes, done, specs = [], [], []
    prof = ConnectionProfile(name="srv")
    flow = FieldDeleteFlow(sess, lambda f, cb: cb(f.result(TIMEOUT)), prof, lambda spec, ok: (specs.append(spec), ok()),
                           notes.append, lambda kind, key: done.append(kind))
    try:
        flow.start(EditRequest("set_delete", ks, b"only", None, 1))
        assert "last member" in specs[0].body and specs[0].title == "Delete set member"
        assert not raw.exists(ks) and done == ["key_gone"]
        flow.start(EditRequest("zset_delete", kz, b"a", b"1", 2))
        assert raw.zrange(kz, 0, -1) == [b"b"] and done[-1] == "saved"
        flow.start(EditRequest("zset_delete", kz, b"b", b"99", 1))          # stale score: refused, not deleted
        assert raw.zscore(kz, b"b") == 2 and done[-1] == "reload"
    finally:
        raw.delete(ks, kz)
