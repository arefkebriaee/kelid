"""R2-C end to end with real widgets: the value panel table selection, the edit dialog and a real server.
Port 6391 via the chaos proxy only; db 15; unique key prefix."""
import pytest
from PySide6.QtWidgets import QApplication

from kelid.domain.profile import ConnectionProfile
from kelid.ui import theme
from kelid.ui.edit_dialog_presenter import EditDialogPresenter
from kelid.ui.edit_dialog_view import EditDialogView
from kelid.ui.edit_targets import EditRequest
from kelid.ui.value_panel_presenter import ValuePanelPresenter
from kelid.ui.value_panel_view import ValuePanelView
from test_chaos_proxy import TIMEOUT, mk_session, prefix, proxy, raw, wait_for   # noqa: F401


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)
    return a


@pytest.fixture
def sess(proxy):
    s, _, _ = mk_session(proxy)
    s.connect().result(TIMEOUT)
    s.set_write_enabled(True).result(TIMEOUT)
    yield s
    s.close()


def pump(app, cond, what):
    wait_for(lambda: (app.processEvents(), cond())[1], what=what)


def test_table_selection_drives_the_buttons_and_the_edit_request(app, sess, raw, prefix):
    k = prefix + b"hl:panel"
    raw.hset(k, mapping={b"a": b"1", b"b": "سلام‌".encode(), b"c": b"\xff\x00"})
    hits = []
    try:
        view = ValuePanelView()
        from kelid.ui.qt_async import QtWatch
        p = ValuePanelPresenter(view, sess, QtWatch())
        view.set_presenter(p)
        p.set_edit_host(hits.append)
        p.set_writable(True)
        view.show()
        p.open(k)
        pump(app, lambda: view.table.rowCount() == 3, "three rows")
        assert view.add_btn.isVisible() and view.add_btn.isEnabled()
        assert not view.edit_btn.isEnabled() and not view.del_btn.isEnabled()          # nothing selected
        by = {view.table.item(r, 0).text(): r for r in range(3)}
        view.table.selectRow(by["b"])
        assert view.edit_btn.isEnabled() and view.del_btn.isEnabled()
        view.edit_btn.click()
        view.del_btn.click()
        view.add_btn.click()
        assert hits[0] == EditRequest("hash_field", k, b"b", "سلام‌".encode())
        assert hits[1] == EditRequest("hash_delete", k, b"b", "سلام‌".encode(), 3)
        assert hits[2] == EditRequest("hash_add", k)
        view.table.clearSelection()
        assert not view.edit_btn.isEnabled() and not view.del_btn.isEnabled()
        p.set_writable(False)
        assert not view.add_btn.isVisible() and not view.edit_btn.isVisible()
    finally:
        raw.delete(k)


def open_editor(sess, req):
    v = EditDialogView()
    done = []
    p = EditDialogPresenter(v, sess, lambda f, cb: cb(f.result(TIMEOUT)), ConnectionProfile(name="srv"),
                            lambda spec, ok: ok(), lambda spec, cb: cb("cancel"), req, lambda k, key: done.append(k))
    v.set_presenter(p)
    p.on_opened()
    return v, p, done


def test_edit_a_field_through_the_real_dialog_keeps_everything_else(app, sess, raw, prefix):
    k = prefix + b"hl:edit"
    val = "سلام‌٣".encode()
    raw.hset(k, mapping={b"keep": b"k", b"f": val})
    raw.pexpire(k, 500_000)
    try:
        v, p, done = open_editor(sess, EditRequest("hash_field", k, b"f", val))
        assert v.windowTitle() == "Edit hash field" and not v.field_edit.isVisibleTo(v) and not v.save.isEnabled()
        v.editor.appendPlainText("!")
        p.on_save()
        assert raw.hget(k, b"f") == val + b"!" or raw.hget(k, b"f") == (v.editor.toPlainText()).encode()
        assert raw.hget(k, b"keep") == b"k" and 490_000 <= raw.pttl(k) <= 500_000 and done == ["saved"]
    finally:
        raw.delete(k)


def test_add_field_and_create_hash_through_the_real_dialog(app, sess, raw, prefix):
    k = prefix + b"hl:new\x00"
    try:
        v, p, done = open_editor(sess, EditRequest("create"))
        assert v.type_combo.isVisibleTo(v) and v.type_combo.count() == 4 and not v.field_edit.isVisibleTo(v)
        v.type_combo.setCurrentText("hash")
        assert v.field_edit.isVisibleTo(v)
        v.key_edit.setText(prefix.decode() + "hl:new\\x00")
        v.field_edit.setText("name")
        v.editor.setPlainText("سلام")
        v.ttl.setText("120")
        assert v.save.isEnabled()
        p.on_save()
        assert raw.hgetall(k) == {b"name": "سلام".encode()} and 100_000 < raw.pttl(k) <= 120_000 and done == ["created"]
        v2, p2, done2 = open_editor(sess, EditRequest("hash_add", k))
        v2.field_edit.setText("second")
        v2.editor.setPlainText("2")
        p2.on_save()
        assert raw.hgetall(k) == {b"name": "سلام".encode(), b"second": b"2"} and done2 == ["saved"]
    finally:
        raw.delete(k)
