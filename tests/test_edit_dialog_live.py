"""The real edit dialog (Qt widgets) + presenter + Session on a real server: bytes in the widget round trip.
Port 6391 via the chaos proxy only; db 15; unique key prefix."""
import pytest
from PySide6.QtWidgets import QApplication

from kelid.domain.profile import ConnectionProfile
from kelid.ui import theme
from kelid.ui.edit_dialog_presenter import EditDialogPresenter
from kelid.ui.edit_dialog_view import EditDialogView
from kelid.ui.edit_targets import EditRequest
from test_chaos_proxy import TIMEOUT, mk_session, prefix, proxy, raw   # noqa: F401


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)
    return a


def open_editor(app, session, key, loaded):
    v = EditDialogView()
    done = []
    p = EditDialogPresenter(v, session, lambda f, cb: cb(f.result(TIMEOUT)), ConnectionProfile(name="srv"),
                            lambda spec, ok: ok(), lambda spec, cb: cb("cancel"),
                            EditRequest("create") if key is None else EditRequest("string", key, None, loaded),
                            lambda kind, k: done.append(kind))
    v.set_presenter(p)
    p.on_opened()
    return v, p, done


@pytest.fixture
def sess(proxy):
    s, _, _ = mk_session(proxy)
    s.connect().result(TIMEOUT)
    s.set_write_enabled(True).result(TIMEOUT)
    yield s
    s.close()


CASES = [
    ("persian_zwnj", "سلام‌دنیا ٣٤٥ ک ی".encode(), "text"),
    ("plain_lines", b"line1\nline2\n", "text"),
    ("crlf", b"a\r\nb\r\n", "raw"),
    ("nbsp", "a b".encode(), "raw"),
    ("binary", bytes(range(256)), "raw"),
    ("bidi_control", "abc‮def".encode(), "text"),
]


@pytest.mark.parametrize("name,value,mode", CASES, ids=[c[0] for c in CASES])
def test_widget_round_trip_saves_only_the_edit(app, sess, raw, prefix, name, value, mode):
    k = prefix + b"dlg:" + name.encode()
    raw.set(k, value, px=600_000)
    try:
        v, p, done = open_editor(app, sess, k, value)
        assert v.modes.checkedButton() is (v.text_btn if mode == "text" else v.raw_btn)
        assert not v.save.isEnabled()                                  # untouched: nothing to save
        if mode == "text":
            v.editor.appendPlainText("!")
            expected = (v.editor.toPlainText()).encode("utf-8")
            assert expected.startswith(value) and expected.endswith(b"!")
        else:
            v.editor.setPlainText(v.editor.toPlainText() + "\\x21")
            expected = value + b"!"
        assert v.save.isEnabled()
        p.on_save()
        assert raw.get(k) == expected and done == ["saved"]
        assert 590_000 <= raw.pttl(k) <= 600_000                       # TTL kept
    finally:
        raw.delete(k)


def test_mode_switch_keeps_the_bytes(app, sess, raw, prefix):
    k = prefix + b"dlg:switch"
    value = "سلام‌".encode()
    raw.set(k, value)
    try:
        v, p, _ = open_editor(app, sess, k, value)
        p.on_mode_changed("raw")
        assert v.editor.toPlainText().isascii()
        p.on_mode_changed("text")
        assert v.editor.toPlainText().encode() == value
        assert not v.save.isEnabled()
    finally:
        raw.delete(k)


def test_create_through_the_real_dialog(app, sess, raw, prefix):
    k = prefix + b"dlg:new\x00key"
    try:
        v, p, done = open_editor(app, sess, None, None)
        v.key_edit.setText("kelid:chaos:" + prefix.decode()[len("kelid:chaos:"):] + "dlg:new\\x00key")
        v.editor.setPlainText("hello سلام")
        v.ttl.setText("120")
        assert v.save.isEnabled()
        p.on_save()
        assert raw.get(k) == "hello سلام".encode() and 100_000 < raw.pttl(k) <= 120_000 and done == ["created"]
    finally:
        raw.delete(k)
