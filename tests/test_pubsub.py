"""Pub/Sub queue, log, filters, gate and presenter rules (FR-PUB-001, -004, -005). No server, no Qt."""
import threading

import pytest

from kelid.domain.profile import ConnectionProfile
from kelid.domain.pubsub import CHANNEL, PATTERN, Filters, Inbox, MessageLog, message
from kelid.services.command_gate import CommandGate, CommandNotAllowed, PubSubGate
from kelid.services.pubsub_session import Event
from kelid.ui.pubsub_presenter import PubSubPresenter, cell


def msg(i, channel=b"c", pattern=None, size=0):
    return message(channel, f"m{i}".encode() + b"x" * size, pattern, ts=0.0)


def test_inbox_drops_the_oldest_and_counts_it():
    box = Inbox(max_items=3)
    for i in range(10):
        box.put(msg(i))
    assert [m.payload for m in box.take()] == [b"m7", b"m8", b"m9"]
    c = box.counts()
    assert (c.received, c.shown, c.dropped, c.waiting) == (10, 3, 7, 0)


def test_inbox_byte_cap_keeps_at_least_one():
    box = Inbox(max_bytes=100)
    for i in range(3):
        box.put(msg(i, size=200))
    assert box.counts().waiting == 1 and box.counts().dropped == 2


def test_gap_marker_is_never_counted_or_dropped():
    box = Inbox(max_items=2)
    box.put(msg(0))
    box.mark("lost")
    for i in range(1, 6):
        box.put(msg(i))
    out = box.take()
    assert [m.gap or m.payload for m in out] == ["lost", b"m4", b"m5"]
    c = box.counts()
    assert c.received == 6 and c.shown + c.dropped + c.waiting == c.received


def test_counting_rule_holds_under_concurrent_use():
    box = Inbox(max_items=500)
    done = threading.Event()

    def produce():
        for i in range(30_000):
            box.put(msg(i))
        done.set()

    t = threading.Thread(target=produce)
    t.start()
    taken = 0
    while not done.is_set() or box.counts().waiting:
        taken += len(box.take(100))
        c = box.counts()
        assert c.received == c.shown + c.dropped + c.waiting
    t.join()
    assert box.counts().shown == taken and box.counts().received == 30_000


def test_payload_is_cut_and_the_true_size_kept():
    m = message(b"c", b"a" * 100, limit=10)
    assert (len(m.payload), m.size, m.truncated) == (10, 100, True)


def test_log_caps_and_reports_view_changes():
    log = MessageLog(max_items=5)
    assert log.append([msg(i) for i in range(4)])[0] == 0
    removed, added = log.append([msg(i) for i in range(4, 8)])
    assert removed == 3 and len(added) == 4
    assert [m.payload for m in log.visible] == [f"m{i}".encode() for i in range(3, 8)]
    assert log.aged_out == 3
    removed, added = log.append([msg(i) for i in range(8, 20)])      # one batch larger than the cap
    assert removed == 5 and [m.payload for m in added] == [f"m{i}".encode() for i in range(15, 20)]


def test_filters():
    log = MessageLog()
    log.append([msg(1, b"Orders"), msg(2, b"user:1", b"user:*"), msg(3, b"user:2")])
    assert [m.channel for m in log.set_filters(Filters(channel="ord"))] == [b"Orders"]
    assert [m.channel for m in log.set_filters(Filters(pattern=b"user:*"))] == [b"user:1"]
    assert [m.channel for m in log.set_filters(Filters(pattern=b""))] == [b"Orders", b"user:2"]
    assert [m.channel for m in log.set_filters(Filters(text="M3"))] == [b"user:2"]
    removed, added = log.append([msg(4), msg(5, b"user:2")])
    assert added == []                                  # the text filter still applies to new messages


def test_gate():
    gate = PubSubGate()
    for name in ("SUBSCRIBE", "PSUBSCRIBE", "UNSUBSCRIBE", "PUNSUBSCRIBE", "PING"):
        gate.check_wire((name, b"x"))
    gate.check_wire(("HELLO", 3))
    for args in (("PUBLISH", "c", "m"), ("GET", "k"), ("MONITOR",), ("CLIENT", "KILL", "1")):
        with pytest.raises(CommandNotAllowed):
            gate.check_wire(args)
    with pytest.raises(CommandNotAllowed):
        CommandGate(write_enabled=True).check(("SUBSCRIBE", "c"))     # never on the browser's connection


class View:
    def __init__(self):
        self.calls = {}

    def __getattr__(self, name):
        return lambda *a: self.calls.__setitem__(name, a)


class Fake:
    def __init__(self):
        self.inbox, self.sent, self.queue, self.stopped = Inbox(max_items=5), [], [], False

    def subscribe(self, kind, name):
        self.sent.append(("sub", kind, name))

    def unsubscribe(self, kind, name):
        self.sent.append(("unsub", kind, name))

    def events(self):
        out, self.queue = self.queue, []
        return out

    def stop(self):
        self.stopped = True


def make():
    v, s = View(), Fake()
    p = PubSubPresenter(v, s, ConnectionProfile(name="t", host="h", port=1))
    p.on_opened()
    return v, s, p


def test_subscribe_names_and_duplicates():
    v, s, p = make()
    p.on_subscribe(0, "orders")
    p.on_subscribe(1, "user:*")
    p.on_subscribe(0, '"a\\xff b"')
    p.on_subscribe(0, "orders")
    assert s.sent == [("sub", CHANNEL, b"orders"), ("sub", PATTERN, b"user:*"), ("sub", CHANNEL, b"a\xff b")]
    assert v.calls["set_state"][0] == "Already subscribed."


def test_refused_subscription_is_not_listed():
    v, s, p = make()
    p.on_subscribe(0, "secret")
    s.queue = [Event("refused", CHANNEL, b"secret", "NOPERM this user has no permissions")]
    p.on_tick()
    assert v.calls["show_subscriptions"][0] == []
    assert "Not allowed to subscribe" in v.calls["set_state"][0]


def test_pause_clear_and_counts():
    v, s, p = make()
    p.on_subscribe(0, "c")
    p.on_pause_toggled(True)
    for i in range(8):
        s.inbox.put(msg(i))
    p.on_tick()
    assert "apply_rows" not in v.calls and v.calls["set_counts"] == ("Received 8", "Dropped 3", True)
    p.on_pause_toggled(False)
    p.on_tick()
    assert len(v.calls["apply_rows"][1]) == 5
    p.on_clear()
    assert v.calls["set_counts"] == ("Received 0", "Dropped 0", False) and v.calls["reset_rows"] == ([],)


def test_lost_connection_waits_for_the_user():
    v, s, p = make()
    p.on_subscribe(0, "c")
    s.queue = [Event("subscribed", CHANNEL, b"c"), Event("lost", text="closed")]
    s.inbox.mark("gap here")
    p.on_tick()
    assert v.calls["set_banner"][1] == "Resubscribe" and len(s.sent) == 1     # no automatic retry
    assert "not connected" in v.calls["show_subscriptions"][0][0]
    assert cell(v.calls["apply_rows"][1][0], 3) == "gap here"
    assert v.calls["set_footer"] == ("0 messages",)                      # the gap row is not a message
    p.on_banner_action()
    assert s.sent[-1] == ("sub", CHANNEL, b"c")


def test_unsubscribe_and_close():
    v, s, p = make()
    p.on_subscribe(0, "a")
    p.on_subscribe(0, "b")
    p.on_sub_selected(1)
    p.on_unsubscribe()
    assert s.sent[-1] == ("unsub", CHANNEL, b"b")
    p.on_unsubscribe_all()
    assert v.calls["show_subscriptions"][0] == []
    p.on_closed()
    assert s.stopped
