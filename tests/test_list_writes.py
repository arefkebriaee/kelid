"""R2-D2: list element edit / remove / insert / push and list create on a real server (FR-LST-002 to -005, FR-KEY-024).
Port 6391 via the chaos proxy only; db 15; unique key prefix."""
import pytest

from kelid.domain import write_results as wr
from kelid.domain.write_commands import (CreateList, ListInsert, ListPush, ListRemove, ListSet, plan)
from test_chaos_proxy import TIMEOUT, mk_session, prefix, proxy, raw, wait_for   # noqa: F401


@pytest.fixture
def sess(proxy):
    s, _, _ = mk_session(proxy)
    s.connect().result(TIMEOUT)
    s.set_write_enabled(True).result(TIMEOUT)
    yield s
    s.close()


def w(s, cmd):
    return s.write(cmd).result(TIMEOUT)


def lst(raw, k):
    return raw.lrange(k, 0, -1)


def test_set_element_pins_length_and_value_and_keeps_the_ttl(sess, raw, prefix):
    k = prefix + b"l:set"
    raw.rpush(k, b"a", b"b", "سلام".encode())
    raw.pexpire(k, 400_000)
    try:
        assert isinstance(w(sess, ListSet(k, 1, 3, b"b", b"B\x00")), wr.Applied)
        assert lst(raw, k) == [b"a", b"B\x00", "سلام".encode()] and raw.pttl(k) > 300_000
        r = w(sess, ListSet(k, 1, 3, b"b", b"x"))                              # stale value
        assert isinstance(r, wr.Conflict) and r.current == b"B\x00"
        raw.lpush(k, b"new")                                                    # indexes shifted: refuse
        r = w(sess, ListSet(k, 1, 3, b"B\x00", b"x"))
        assert isinstance(r, wr.ListChanged) and r.length == 4 and lst(raw, k)[2] == b"B\x00"
    finally:
        raw.delete(k)


def test_set_element_same_length_but_shifted_values_conflicts(sess, raw, prefix):
    k = prefix + b"l:shift"
    raw.rpush(k, b"a", b"b", b"c")
    try:
        raw.lpush(k, b"z")
        raw.rpop(k)                                                             # same length, everything shifted
        r = w(sess, ListSet(k, 1, 3, b"b", b"x"))
        assert isinstance(r, wr.Conflict) and r.current == b"a" and lst(raw, k) == [b"z", b"a", b"b"]
    finally:
        raw.delete(k)


def test_remove_targets_the_index_not_equal_values(sess, raw, prefix):
    k = prefix + b"l:rem"
    raw.rpush(k, b"x", b"a", b"x")
    raw.pexpire(k, 400_000)
    try:
        r = w(sess, ListRemove(k, 2, 3, b"x"))
        assert isinstance(r, wr.Deleted) and r.left == 2 and lst(raw, k) == [b"x", b"a"] and raw.pttl(k) > 300_000
        assert isinstance(w(sess, ListRemove(k, 0, 2, b"a")), wr.Conflict)
        assert isinstance(w(sess, ListRemove(k, 0, 5, b"x")), wr.ListChanged)
        assert w(sess, ListRemove(k, 0, 2, b"x")).left == 1
        r = w(sess, ListRemove(k, 0, 1, b"a"))
        assert r.left == 0 and not raw.exists(k)
        assert isinstance(w(sess, ListRemove(k, 0, 1, b"a")), wr.Missing)
        assert not [x for x in raw.keys(prefix + b"*") if b"marker" in x]
    finally:
        raw.delete(k)


def test_insert_before_and_after_with_duplicates(sess, raw, prefix):
    k = prefix + b"l:ins"
    raw.rpush(k, b"x", b"x", b"y")
    try:
        assert isinstance(w(sess, ListInsert(k, 1, 3, b"x", b"N", "before")), wr.Applied)
        assert lst(raw, k) == [b"x", b"N", b"x", b"y"]
        assert isinstance(w(sess, ListInsert(k, 3, 4, b"y", b"M", "after")), wr.Applied)
        assert lst(raw, k) == [b"x", b"N", b"x", b"y", b"M"]
        assert isinstance(w(sess, ListInsert(k, 0, 5, b"x", b"Q", "before")), wr.Applied)
        assert lst(raw, k) == [b"Q", b"x", b"N", b"x", b"y", b"M"]
        assert isinstance(w(sess, ListInsert(k, 0, 5, b"x", b"Q", "after")), wr.ListChanged)
        assert isinstance(w(sess, ListInsert(k, 1, 6, b"nope", b"Q", "after")), wr.Conflict)
    finally:
        raw.delete(k)


def test_push_head_tail_and_never_recreates(sess, raw, prefix):
    k = prefix + b"l:push"
    raw.rpush(k, b"m")
    try:
        assert isinstance(w(sess, ListPush(k, "tail", b"t", 1)), wr.Applied)
        assert isinstance(w(sess, ListPush(k, "head", b"h", 2)), wr.Applied)
        assert lst(raw, k) == [b"h", b"m", b"t"]
        raw.delete(k)
        assert isinstance(w(sess, ListPush(k, "tail", b"t")), wr.Missing) and not raw.exists(k)
        raw.set(k, b"v")
        assert isinstance(w(sess, ListPush(k, "tail", b"t")), wr.WrongType)
    finally:
        raw.delete(k)


def test_create_list_is_all_or_nothing(sess, raw, prefix):
    k = prefix + b"l:new"
    try:
        assert isinstance(w(sess, CreateList(k, (b"a", b"\xff"), 90_000)), wr.Applied)
        assert lst(raw, k) == [b"a", b"\xff"] and 80_000 < raw.pttl(k) <= 90_000
        assert isinstance(w(sess, CreateList(k, (b"z",))), wr.Exists) and lst(raw, k) == [b"a", b"\xff"]
    finally:
        raw.delete(k)


def test_validation():
    for bad in (lambda: ListSet(b"k", 3, 3, b"a", b"b"), lambda: ListSet(b"k", -1, 3, b"a", b"b"),
                lambda: ListRemove(b"k", 0, 0, b"a"), lambda: ListInsert(b"k", 0, 1, b"a", b"b", "in"),
                lambda: ListPush(b"k", "middle", b"v"), lambda: CreateList(b"k", ()), lambda: ListSet("k", 0, 1, b"a", b"b")):
        with pytest.raises((ValueError, TypeError)):
            bad()
    assert ListRemove(b"k", 1, 3, b"a").marker == ListRemove(b"k", 1, 3, b"a").marker
    assert ListRemove(b"k", 1, 3, b"a").marker != ListRemove(b"k", 2, 3, b"a").marker


@pytest.mark.parametrize("cmdf,setup,expect", [
    (lambda k: ListSet(k, 1, 3, b"b", b"B"), [b"a", b"B", b"c"], "matches_new"),
    (lambda k: ListSet(k, 1, 3, b"b", b"B"), [b"a", b"b", b"c"], "matches_old"),
    (lambda k: ListSet(k, 1, 3, b"b", b"B"), [b"a", b"q", b"c"], "different"),
    (lambda k: ListSet(k, 1, 3, b"b", b"B"), [b"z", b"a", b"b", b"c"], "different"),
    (lambda k: ListRemove(k, 1, 3, b"b"), [b"a", b"c"], "matches_new"),
    (lambda k: ListRemove(k, 1, 3, b"b"), [b"a", b"b", b"c"], "matches_old"),
    (lambda k: ListRemove(k, 1, 3, b"b"), [b"a", b"q", b"c"], "different"),
    (lambda k: ListInsert(k, 1, 3, b"b", b"N", "before"), [b"a", b"N", b"b", b"c"], "matches_new"),
    (lambda k: ListInsert(k, 1, 3, b"b", b"N", "after"), [b"a", b"b", b"N", b"c"], "matches_new"),
    (lambda k: ListInsert(k, 1, 3, b"b", b"N", "after"), [b"a", b"b", b"c"], "matches_old"),
    (lambda k: ListPush(k, "tail", b"t", 2), [b"a", b"b", b"t"], "matches_new"),
    (lambda k: ListPush(k, "head", b"h", 2), [b"h", b"a", b"b"], "matches_new"),
    (lambda k: ListPush(k, "tail", b"t", 2), [b"a", b"b"], "matches_old"),
    (lambda k: ListPush(k, "tail", b"t"), [b"a", b"b"], "different"),
    (lambda k: CreateList(k, (b"a",)), [b"a"], "matches_new"),
    (lambda k: CreateList(k, (b"a",)), [b"b"], "different"),
    (lambda k: CreateList(k, (b"a",)), None, "matches_old"),
])
def test_verify_after_an_unknown_outcome(sess, raw, prefix, proxy, cmdf, setup, expect):
    k = prefix + b"v:" + str(id(cmdf)).encode()
    cmd = cmdf(k)
    raw.delete(k)
    if setup:
        raw.rpush(k, *setup)
    try:
        sess.ledger.mark_unknown(7, cmd)
        m = proxy.mark()
        assert sess.verify(7).result(TIMEOUT) == expect
        assert not ({b"LSET", b"LREM", b"LINSERT", b"LPUSH", b"RPUSH", b"EVALSHA", b"EVAL", b"DEL"} & set(proxy.names(m)))
    finally:
        raw.delete(k)


def test_lost_reply_never_replays_a_list_write(sess, raw, prefix, proxy):
    k = prefix + b"l:lost"
    raw.rpush(k, b"a")
    try:
        w(sess, ListSet(k, 0, 1, b"a", b"a"))                                  # warm the script cache
        m = proxy.mark()
        proxy.arm(lambda c: c[0].upper() == b"EVALSHA" and c[3] == k, "drop")
        r = w(sess, ListSet(k, 0, 1, b"a", b"b"))
        assert isinstance(r, wr.OutcomeUnknown)
        wait_for(lambda: lst(raw, k) == [b"b"], what="server applied")
        assert proxy.names(m).count(b"EVALSHA") == 1 and b"EVAL" not in proxy.names(m)
    finally:
        raw.delete(k)


def test_plans_are_exact_and_explained():
    for cmd, destructive in [(ListSet(b"k", 0, 2, b"a", b"b"), False), (ListRemove(b"k", 0, 2, b"a"), True),
                             (ListInsert(b"k", 0, 2, b"a", b"b", "after"), False), (ListPush(b"k", "head", b"v"), False),
                             (CreateList(b"k", (b"a",), 5000), False)]:
        p = plan(cmd)
        assert len(p.steps) == 1 and p.steps[0][0] == b"EVALSHA" and p.destructive is destructive and p.note
