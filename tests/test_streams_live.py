"""Stream reads against the throwaway Redis on 6391 (db 15, own key prefix), RESP2 and RESP3."""
import os
import socket
import time
import uuid

import pytest
import redis

from kelid.domain.profile import ConnectionProfile
from kelid.domain.streams import StreamId
from kelid.services import stream_reads
from kelid.services.session import Session

ADDR = os.environ.get("KELID_TEST_REDIS", "127.0.0.1:6391")
HOST, _, _PORT = ADDR.rpartition(":")
PORT = int(_PORT or 0)
DB = 15
T = 30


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
    c = redis.Redis(host=HOST, port=PORT, db=DB, protocol=2, socket_timeout=30)
    prefix = f"kelid:stm:{uuid.uuid4().hex}:".encode()
    c.key = lambda name: prefix + name.encode()
    yield c
    stale = list(c.scan_iter(match=prefix + b"*", count=1000))
    if stale:
        c.delete(*stale)
    c.close()


@pytest.fixture(scope="module", params=["2", "3"], ids=["resp2", "resp3"])
def sess(request):
    s = Session(ConnectionProfile(name="stm", host=HOST, port=PORT, db=DB, resp=request.param,
                                  connect_timeout=3, command_timeout=20), lambda: None)
    s.connect().result(T)
    yield s
    s.close()


def fill(raw, key, n):
    raw.delete(key)
    pipe = raw.pipeline(transaction=False)
    for i in range(1, n + 1):
        pipe.xadd(key, {b"n": str(i).encode()}, id=f"{i}-0")
    pipe.execute()


def numbers(page):
    return [e.id.ms for e in page.entries]


def test_pages_both_ways_without_gaps_or_repeats(sess, raw):
    k = raw.key("paging")
    fill(raw, k, 250)
    first = sess.stream_entries(k).result(T)
    assert numbers(first) == list(range(250, 150, -1)) and first.has_older and not first.has_newer
    second = sess.stream_entries(k, older_than=first.entries[-1].id).result(T)
    third = sess.stream_entries(k, older_than=second.entries[-1].id).result(T)
    assert numbers(second) == list(range(150, 50, -1)) and second.has_newer
    assert numbers(third) == list(range(50, 0, -1)) and not third.has_older
    back = sess.stream_entries(k, newer_than=third.entries[0].id).result(T)
    assert numbers(back) == numbers(second) and back.has_newer and back.has_older
    top = sess.stream_entries(k, newer_than=back.entries[0].id).result(T)
    assert numbers(top) == numbers(first) and not top.has_newer          # exactly a page above: that is the newest page


def test_exactly_one_page_has_no_older(sess, raw):
    k = raw.key("exact")
    fill(raw, k, 100)
    page = sess.stream_entries(k).result(T)
    assert len(page.entries) == 100 and not page.has_older


def test_bounds_and_trim_while_paging(sess, raw):
    k = raw.key("trim")
    fill(raw, k, 300)
    page = sess.stream_entries(k, lo="10", hi="20").result(T)
    assert numbers(page) == list(range(20, 9, -1)) and not page.has_older
    first = sess.stream_entries(k).result(T)
    raw.xtrim(k, maxlen=50, approximate=False)
    older = sess.stream_entries(k, older_than=first.entries[-1].id).result(T)
    assert older.entries == () and older.has_newer and not older.missing


def test_byte_cap_shortens_a_page_and_loses_nothing(sess, raw):
    k = raw.key("large")
    raw.delete(k)
    for i in range(1, 41):
        raw.xadd(k, {b"v": b"x" * 100_000}, id=f"{i}-0")
    seen: list[int] = []
    older = None
    for _ in range(10):
        page = stream_reads.entries(sess._exec, k, older_than=older, cap=1_000_000) if older else \
            stream_reads.entries(sess._exec, k, cap=1_000_000)
        assert len(page.entries) <= 20
        seen += numbers(page)
        if not page.has_older:
            break
        older = page.entries[-1].id
    assert seen == list(range(40, 0, -1))


def test_duplicate_and_binary_fields_survive_the_wire(sess, raw):
    k = raw.key("dup")
    raw.delete(k)
    raw.execute_command("XADD", k, "1-0", "a", "1", "a", b"\x00\xff")
    assert sess.stream_entries(k).result(T).entries[0].fields == ((b"a", b"1"), (b"a", b"\x00\xff"))
    assert sess.stream_entry(k, StreamId(1, 0)).result(T).fields[1] == (b"a", b"\x00\xff")
    assert sess.stream_entry(k, StreamId(9, 0)).result(T) is None


def test_summary_empty_and_missing(sess, raw):
    k = raw.key("empty")
    fill(raw, k, 2)
    raw.xdel(k, "1-0", "2-0")
    s = sess.stream_summary(k).result(T)
    assert (s.length, s.first_id, s.last_generated_id, s.groups) == (0, None, StreamId(2, 0), 0)
    page = sess.stream_entries(k).result(T)
    assert page.entries == () and not page.missing
    assert sess.stream_entries(raw.key("nope")).result(T).missing


def test_groups_consumers_pending_and_no_state_change(sess, raw):
    k = raw.key("group")
    fill(raw, k, 1200)
    raw.xgroup_create(k, "g", id="0")
    raw.xreadgroup("g", "alice", {k: ">"}, count=800)
    raw.xreadgroup("g", "bob", {k: ">"}, count=300)
    before = raw.xpending_range(k, "g", "-", "+", 2000)

    group, = sess.stream_groups(k).result(T)
    assert (group.name, group.consumers, group.pending, group.last_delivered) == (b"g", 2, 1100, StreamId(1100, 0))
    assert {c.name: c.pending for c in sess.stream_consumers(k, b"g").result(T)} == {b"alice": 800, b"bob": 300}
    summary = sess.stream_pending_summary(k, b"g").result(T)
    assert summary.count == 1100 and summary.first_id == StreamId(1, 0) and dict(summary.consumers)[b"bob"] == 300

    first = sess.stream_pending(k, b"g").result(T)
    second = sess.stream_pending(k, b"g", start=first.next_start).result(T)
    third = sess.stream_pending(k, b"g", start=second.next_start).result(T)
    assert [len(p.rows) for p in (first, second, third)] == [500, 500, 100] and third.next_start is None
    assert [r.id.ms for p in (first, second, third) for r in p.rows] == list(range(1, 1101))
    bob = sess.stream_pending(k, b"g", consumer=b"bob").result(T)
    assert len(bob.rows) == 300 and {r.consumer for r in bob.rows} == {b"bob"}
    assert sess.stream_pending(k, b"g", idle_ms=3_600_000).result(T).rows == ()

    after = raw.xpending_range(k, "g", "-", "+", 2000)
    assert [(r["message_id"], r["consumer"], r["times_delivered"]) for r in after] == \
        [(r["message_id"], r["consumer"], r["times_delivered"]) for r in before]


def test_every_command_on_the_wire_is_bounded(sess, raw):
    k = raw.key("log")
    fill(raw, k, 5)
    sess.log.clear()
    sess.stream_entries(k).result(T)
    text = " ".join(str(e) for e in sess.log.snapshot())
    assert "XREVRANGE" in text and "COUNT" in text and "XREADGROUP" not in text


@pytest.mark.skipif(os.environ.get("KELID_LARGE") != "1", reason="large data: set KELID_LARGE=1")
def test_large_stream_and_pending_list_stay_within_budget(sess, raw):
    """NFR-PERF-010 and FR-STM-008: first pages under 1 s with 1M entries and 100k pending."""
    k = raw.key("big")
    if raw.xlen(k) == 0:
        for base in range(0, 1_000_000, 20_000):
            pipe = raw.pipeline(transaction=False)
            for i in range(base + 1, base + 20_001):
                pipe.xadd(k, {b"n": b"%d" % i, b"v": b"x" * 40}, id=f"{i}-0")
            pipe.execute()
        raw.xgroup_create(k, "g", id="0")
        raw.xreadgroup("g", "c", {k: ">"}, count=100_000)

    def timed(future_of):
        start = time.perf_counter()
        result = future_of().result(T)
        return result, time.perf_counter() - start

    page, first = timed(lambda: sess.stream_entries(k))
    assert len(page.entries) == 100 and page.entries[0].id.ms == 1_000_000 and first < 1.0
    deep, middle = timed(lambda: sess.stream_entries(k, older_than=StreamId(500_000, 0)))
    assert deep.entries[0].id.ms == 499_999 and middle < 1.0
    pend, pending_s = timed(lambda: sess.stream_pending(k, b"g"))
    assert len(pend.rows) == 500 and pending_s < 1.0
    _, idle_s = timed(lambda: sess.stream_pending(k, b"g", idle_ms=3_600_000))
    print(f"\nfirst {first * 1000:.1f} ms, middle {middle * 1000:.1f} ms, pending {pending_s * 1000:.1f} ms, "
          f"idle filter {idle_s * 1000:.1f} ms")
