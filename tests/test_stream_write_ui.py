"""The write screens of streams and Pub/Sub: presenters with fake views, and the real widgets offscreen."""
import pytest
from PySide6.QtWidgets import QApplication

from kelid.domain import write_results as wr
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import Publish, StreamAck, StreamAdd, StreamDelete
from kelid.ui import theme
from kelid.ui.add_entry_dialog_presenter import AddEntryDialogPresenter
from kelid.ui.add_entry_dialog_view import AddEntryDialogView
from kelid.ui.edit_targets import EditRequest
from kelid.ui.publish_dialog_presenter import PublishDialogPresenter, channel_text
from kelid.ui.publish_dialog_view import PublishDialogView
from kelid.ui.stream_write_flow import StreamWriteFlow

PROD = ConnectionProfile(name="prod1", env="prod")
LOCAL = ConnectionProfile(name="dev1")


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)
    return a


class Session:
    def __init__(self, result=None, checked="matches_old"):
        self.sent, self.result, self.checked = [], result, checked

    def write(self, cmd):
        self.sent.append(cmd)
        return self.result

    def verify(self, op):
        return self.checked


def watch(value, done):          # the fake session returns the result itself
    done(value)


def confirmer(seen, accept=True):
    def ask(spec, on_accepted):
        seen.append(spec)
        if accept:
            on_accepted()
    return ask


def test_delete_and_ack_confirm_then_say_what_happened():
    seen, said, done = [], [], []
    s = Session(wr.EntryDeleted(1, 1))
    flow = StreamWriteFlow(s, watch, PROD, confirmer(seen), said.append, lambda k, key: done.append(k))
    flow.start(EditRequest("stream_delete", b"k", b"1-1"))
    assert s.sent == [StreamDelete(b"k", b"1-1")] and seen[0].expected == "prod1" and seen[0].destructive
    assert said == ["Deleted entry 1-1"] and done == ["saved"]
    s.result = wr.AckDone(2, 1, 2)
    rows = ((b"1-1", b"one", 1), (b"2-1", b"two", 3))
    flow.start(EditRequest("stream_ack", b"k", b"g", rows=rows))
    assert s.sent[-1] == StreamAck(b"k", b"g", rows) and seen[-1].expected == "prod1"
    assert any("2-1" in line and "two" in line for line in seen[-1].commands)
    assert said[-1].startswith("Acknowledged 1 of 2")


@pytest.mark.parametrize("kind,checked,said_after", [
    ("stream_delete", "matches_new", "no longer in the stream"), ("stream_delete", "matches_old", "still in the stream"),
    ("stream_ack", "different", "Some of these entries are still pending")])
def test_a_lost_delete_or_ack_offers_check_now_and_is_never_resent(kind, checked, said_after):
    seen, said, done = [], [], []
    s = Session(wr.OutcomeUnknown(3, 1, "lost"), checked=checked)
    flow = StreamWriteFlow(s, watch, LOCAL, confirmer(seen), said.append, lambda k, key: done.append(k))
    flow.start(EditRequest(kind, b"k", b"1-1", rows=((b"1-1", b"one", 1),)))
    assert [x.ok_label for x in seen][-1] == "Check now" and seen[-1].decision and len(s.sent) == 1
    assert said_after in said[-1] and done == ["reload"]


def test_a_publish_result_after_closing_is_still_told(app):
    pending, said = [], []
    v = PublishDialogView()
    p = PublishDialogPresenter(v, Session("future"), lambda f, done: pending.append(done), LOCAL, confirmer([]),
                               b"c", said.append)
    v.set_presenter(p)
    p.on_opened()
    v.publish.click()
    v.reject()
    pending[0](wr.OutcomeUnknown(1, 1, "lost"))
    assert "may or may not have been delivered" in said[0]


def test_nothing_is_sent_without_confirmation():
    s = Session()
    StreamWriteFlow(s, watch, LOCAL, confirmer([], accept=False), print, print).start(
        EditRequest("stream_delete", b"k", b"1-1"))
    assert s.sent == []


def add_dialog(app, session, profile=LOCAL, seen=None, said=None, done=None):
    v = AddEntryDialogView()
    p = AddEntryDialogPresenter(v, session, watch, profile, confirmer(seen if seen is not None else []), b"k", b"5-0",
                                (said if said is not None else []).append,
                                lambda kind, key: (done if done is not None else []).append(kind))
    v.set_presenter(p)
    p.on_opened()
    return v, p


def test_add_entry_builds_the_fields_in_order(app):
    s, seen, said, done = Session(wr.EntryAdded(1, b"9-0")), [], [], []
    v, _ = add_dialog(app, s, seen=seen, said=said, done=done)
    assert not v.add.isEnabled() and v.threshold.isEnabled() is False
    v.name.setText("f"); v.value.setPlainText("one")
    v.add_field.click()
    assert not v.add.isEnabled()                              # the second field has no name yet
    v.name.setText("f"); v.value.setPlainText("سلام")
    v.add.click()
    assert s.sent == [StreamAdd(b"k", ((b"f", b"one"), (b"f", "سلام".encode())), after=b"5-0")]
    assert seen[0].expected is None and not seen[0].decision
    assert said == ["Added entry 9-0"] and done == ["saved"]


def test_add_with_trim_on_prod_needs_the_name_and_bad_input_blocks(app):
    s, seen = Session(wr.Missing(1)), []
    v, _ = add_dialog(app, s, PROD, seen)
    v.name.setText("f")
    v.id_edit.setText("nope")
    assert not v.add.isEnabled() and "milliseconds" in v.error.text()
    v.id_edit.setText("")
    v.trim.setCurrentIndex(1); v.threshold.setText("0")
    assert not v.add.isEnabled()
    v.threshold.setText("100")
    v.add.click()
    assert seen[0].expected == "prod1" and seen[0].decision and s.sent[0].trim.threshold == b"100"
    assert "no longer exists" in v.error.text()


def test_add_with_a_lost_reply_offers_check_now(app):
    s = Session(wr.OutcomeUnknown(7, 1, "lost"), checked="matches_new")
    v, _ = add_dialog(app, s)
    v.name.setText("f")
    v.add.click()
    assert "may duplicate" in v.error.text() and not v.check.isHidden()
    v.check.click()
    assert "matching entry exists" in v.error.text() and v.check.isHidden() and len(s.sent) == 1


def test_publish_stays_open_and_reports_receivers(app):
    s, seen = Session(wr.Published(1, 0)), []
    v = PublishDialogView()
    p = PublishDialogPresenter(v, s, watch, PROD, confirmer(seen), b"news")
    v.set_presenter(p)
    p.on_opened()
    assert v.channel.text() == "news" and v.publish.isEnabled()
    v.publish.click()
    assert s.sent == [Publish(b"news", b"")] and v.status.text() == "Published. No subscribers received it."
    assert seen[0].decision and seen[0].expected is None and seen[0].body.startswith("PRODUCTION")
    v.message.setPlainText("hi")
    s.result = wr.OutcomeUnknown(2, 1, "lost")
    v.publish.click()
    assert "cannot be checked" in v.error.text() and len(s.sent) == 2
    v.channel.setText("")
    assert not v.publish.isEnabled()


def test_channel_names_round_trip_through_the_box(app):
    for name in (b"plain", "کانال".encode(), b"a\x00\xff", b'"quoted"'):
        v = PublishDialogView()
        p = PublishDialogPresenter(v, Session(), watch, LOCAL, confirmer([]), name)
        v.set_presenter(p)
        p.on_opened()
        assert p._channel() == name, channel_text(name)


@pytest.mark.parametrize("make", [AddEntryDialogView, PublishDialogView])
def test_dialogs_hold_their_minimum_size(app, make):
    v = make()
    v.set_presenter(type("P", (), {"__getattr__": lambda s, n: lambda *a: None})())
    v.resize(*theme.MIN_EDIT_DIALOG)
    v.show()
    app.processEvents()
    assert v.minimumSizeHint().width() <= theme.MIN_EDIT_DIALOG[0]
    assert v.minimumSizeHint().height() <= theme.MIN_EDIT_DIALOG[1]
    v.hide()


# ---- the real app on a throwaway server ----------------------------------------------------------------------------
def test_stream_viewer_offers_the_actions_on_the_right_tab(app):
    from kelid.ui.stream_view import StreamView
    from kelid.ui.stream_presenter import StreamPresenter
    from kelid.domain import streams as st
    got = []
    view = StreamView()
    class Reads:
        def __getattr__(self, name): return lambda *a: None
    p = StreamPresenter(view, Reads(), lambda f, done: None)
    view.set_presenter(p)
    p.set_edit_host(got.append)
    p.open(b"k")
    sid = st.StreamId(5, 0)
    p._on_entries(st.EntryPage((st.Entry(sid, ((b"f", b"v"),)),)))
    assert view.add_btn.isEnabled() and view.delete_btn.isEnabled() and not view.delete_btn.isHidden()
    view.delete_btn.click(); view.add_btn.click()
    assert [(r.kind, r.field, r.loaded) for r in got] == [("stream_delete", b"5-0", None), ("stream_add", None, b"5-0")]
    p.on_tab("groups")
    assert view.delete_btn.isHidden() and not view.ack_btn.isEnabled()
    p._group, p._group_tab = b"g", "pending"
    p._pending_page = st.PendingPage((st.PendingRow(sid, b"one", 10, 2),), None)
    p._render_pending()
    view.pending.selectRow(0)
    assert view.ack_btn.isEnabled() and view.ack_btn.text() == "Acknowledge (1)"
    view.ack_btn.click()
    assert got[-1].kind == "stream_ack" and got[-1].rows == ((b"5-0", b"one", 2),)
