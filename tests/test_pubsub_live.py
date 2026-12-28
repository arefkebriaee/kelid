"""The Pub/Sub connection against the throwaway Redis on 6391, RESP2 and RESP3. Publishes only to its own channels."""
import os
import socket
import time
import uuid

import pytest
import redis

from kelid.services.command_log import CommandLog
from kelid.domain.profile import ConnectionProfile
from kelid.domain.pubsub import CHANNEL, PATTERN, Inbox
from kelid.services.pubsub_session import PubSubSession

ADDR = os.environ.get("KELID_TEST_REDIS", "127.0.0.1:6391")
HOST, _, _PORT = ADDR.rpartition(":")
PORT = int(_PORT or 0)


def _reachable() -> bool:
    if HOST not in ("127.0.0.1", "localhost", "::1") or PORT in (0, 6379):
        return False
    try:
        with socket.create_connection((HOST, PORT), timeout=1.0):
            return True
    except OSError:
        return False


if not _reachable():
    pytest.skip(f"throwaway Redis at {ADDR} is not reachable", allow_module_level=True)


@pytest.fixture(scope="module")
def raw():
    c = redis.Redis(host=HOST, port=PORT, protocol=2, socket_timeout=10)
    c.prefix = f"kelid:ps:{uuid.uuid4().hex}:".encode()
    yield c
    c.close()


@pytest.fixture(params=["2", "3"], ids=["resp2", "resp3"])
def proto(request):
    return int(request.param)


@pytest.fixture
def make(proto):
    made = []

    def build(ping_every=30.0, **profile):
        p = ConnectionProfile(name="ps", host=HOST, port=PORT, **profile)
        log = CommandLog()
        s = PubSubSession(p, lambda: profile.get("_password"), log, Inbox(), protocol_provider=lambda: proto,
                          ping_every=ping_every)
        s.log, s.seen = log, []
        made.append(s)
        return s

    yield build
    for s in made:
        s.stop()
        assert s.join(), "the reader thread did not end"


def until(check, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


def saw(s, what):
    s.seen += s.events()
    return [e for e in s.seen if e.what == what]


def take(s, n):
    out = []
    assert until(lambda: out.extend(s.inbox.take()) or len(out) >= n), out
    return out


def test_channel_and_pattern_with_binary_data(make, raw):
    s = make()
    chan, pat = raw.prefix + b"\xff bin", raw.prefix + b"user:*"
    s.subscribe(CHANNEL, chan)
    s.subscribe(PATTERN, pat)
    assert until(lambda: len(saw(s, "subscribed")) == 2), s.seen
    raw.publish(chan, b"\x00\xfe\r\n")
    raw.publish(raw.prefix + b"user:7", b"seven")
    a, b = take(s, 2)
    assert (a.channel, a.payload, a.pattern) == (chan, b"\x00\xfe\r\n", None)
    assert (b.channel, b.payload, b.pattern) == (raw.prefix + b"user:7", b"seven", pat)


def test_unsubscribe_stops_delivery(make, raw):
    s = make()
    one, two = raw.prefix + b"one", raw.prefix + b"two"
    s.subscribe(CHANNEL, one)
    s.subscribe(CHANNEL, two)
    assert until(lambda: len(saw(s, "subscribed")) == 2)
    s.unsubscribe(CHANNEL, one)
    assert until(lambda: raw.pubsub_numsub(one)[0][1] == 0)
    raw.publish(one, b"no")
    raw.publish(two, b"yes")
    assert [m.payload for m in take(s, 1)] == [b"yes"]


def test_large_and_split_payloads(make, raw):
    s = make()
    chan = raw.prefix + b"big"
    s.subscribe(CHANNEL, chan)
    assert until(lambda: saw(s, "subscribed"))
    for i in range(20):
        raw.publish(chan, bytes([65 + i]) * 1_000_000)
    got = take(s, 20)
    assert [m.size for m in got] == [1_000_000] * 20 and all(m.truncated for m in got)
    assert [m.payload[:1] for m in got] == [bytes([65 + i]) for i in range(20)]


def test_ping_keeps_an_idle_connection(make, raw):
    s = make(ping_every=0.2)
    chan = raw.prefix + b"idle"
    s.subscribe(CHANNEL, chan)
    assert until(lambda: saw(s, "subscribed"))
    time.sleep(1.0)
    raw.publish(chan, b"still here")
    assert take(s, 1)[0].payload == b"still here" and not saw(s, "lost")


def test_killed_connection_leaves_a_gap_and_does_not_come_back(make, raw):
    before = {c["id"] for c in raw.client_list(_type="pubsub")}
    s = make()
    chan = raw.prefix + b"kill"
    s.subscribe(CHANNEL, chan)
    assert until(lambda: saw(s, "subscribed"))
    mine = [c["id"] for c in raw.client_list(_type="pubsub") if c["id"] not in before]
    assert len(mine) == 1
    raw.client_kill_filter(_id=mine[0])
    assert until(lambda: saw(s, "lost")), s.seen
    assert [bool(m.gap) for m in s.inbox.take()] == [True]
    time.sleep(0.3)
    assert raw.pubsub_numsub(chan)[0][1] == 0          # nothing resubscribed by itself
    s.subscribe(CHANNEL, chan)                         # the user's Resubscribe starts a new connection
    assert until(lambda: len(saw(s, "subscribed")) == 2)


def test_stop_is_quick_and_closes_the_connection(make, raw):
    s = make()
    chan = raw.prefix + b"stop"
    s.subscribe(CHANNEL, chan)
    assert until(lambda: saw(s, "subscribed"))
    t0 = time.monotonic()
    s.stop()
    assert s.join() and time.monotonic() - t0 < 1.0
    assert until(lambda: raw.pubsub_numsub(chan)[0][1] == 0)


def test_denied_channel_is_refused_and_others_keep_working(make, raw):
    user, ok = f"kelid-ps-{uuid.uuid4().hex[:8]}", raw.prefix + b"ok"
    raw.execute_command("ACL", "SETUSER", user, "on", "nopass", "resetchannels", b"&" + ok, "+@all")
    try:
        s = make(username=user)
        s._password = lambda: "x"
        s.subscribe(CHANNEL, ok)
        s.subscribe(CHANNEL, raw.prefix + b"secret")
        assert until(lambda: saw(s, "refused") and saw(s, "subscribed")), s.seen
        assert saw(s, "refused")[0].name == raw.prefix + b"secret"
        raw.publish(ok, b"fine")
        assert take(s, 1)[0].payload == b"fine"
    finally:
        raw.execute_command("ACL", "DELUSER", user)


def test_log_shows_commands_but_not_messages(make, raw):
    s = make()
    chan = raw.prefix + b"log"
    s.subscribe(CHANNEL, chan)
    assert until(lambda: saw(s, "subscribed"))
    raw.publish(chan, b"payload-in-log?")
    take(s, 1)
    entries = s.log.snapshot()
    assert any(e.command == "SUBSCRIBE" and e.status == "ok" for e in entries)
    assert not any("payload-in-log" in str(e) for e in entries)


def test_unreachable_server_reports_it(proto):
    s = PubSubSession(ConnectionProfile(name="ps", host="127.0.0.1", port=1, connect_timeout=1), lambda: None,
                      CommandLog(), Inbox(), protocol_provider=lambda: proto)
    s.subscribe(CHANNEL, b"c")
    assert until(lambda: any(e.what == "failed" for e in s.events()), 5)
