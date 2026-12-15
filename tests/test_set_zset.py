"""R2-D1: set and sorted-set add / edit score / remove and create on a real server (FR-SET-*, FR-ZST-*).
Port 6391 via the chaos proxy only; db 15; unique key prefix."""
import pytest

from kelid.domain import write_results as wr
from kelid.domain.write_commands import (CreateSet, CreateZset, SetAdd, SetRemove, ZsetAdd, ZsetRemove, ZsetSetScore,
                                         plan, score_problem)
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


def test_set_add_remove_and_last_member(sess, raw, prefix):
    k = prefix + b"s:a"
    raw.sadd(k, b"x")
    raw.pexpire(k, 400_000)
    try:
        assert isinstance(w(sess, SetAdd(k, "سلام\x00".encode())), wr.Applied)
        assert isinstance(w(sess, SetAdd(k, b"x")), wr.Present)
        assert raw.smembers(k) == {b"x", "سلام\x00".encode()} and raw.pttl(k) > 300_000
        assert w(sess, SetRemove(k, b"x")).left == 1
        assert isinstance(w(sess, SetRemove(k, b"x")), wr.FieldMissing)
        r = w(sess, SetRemove(k, "سلام\x00".encode()))
        assert isinstance(r, wr.Deleted) and r.left == 0 and not raw.exists(k)
        assert isinstance(w(sess, SetRemove(k, b"x")), wr.Missing)
        assert isinstance(w(sess, SetAdd(k, b"x")), wr.Missing)
    finally:
        raw.delete(k)


def test_set_wrong_type(sess, raw, prefix):
    k = prefix + b"s:wt"
    raw.set(k, b"v")
    try:
        r = w(sess, SetAdd(k, b"m"))
        assert isinstance(r, wr.WrongType) and r.actual == "string" and raw.get(k) == b"v"
    finally:
        raw.delete(k)


def test_zset_add_edit_remove_with_conflicts_and_ttl(sess, raw, prefix):
    k = prefix + b"z:a"
    raw.zadd(k, {b"a": 1.5, b"b": 2})
    raw.pexpire(k, 400_000)
    try:
        assert isinstance(w(sess, ZsetAdd(k, b"c", b"-3")), wr.Applied)
        r = w(sess, ZsetAdd(k, b"c", b"9"))                                 # exists: a conflict carrying its score
        assert isinstance(r, wr.Conflict) and float(r.current) == -3
        assert isinstance(w(sess, ZsetSetScore(k, b"a", b"1.5", b"10")), wr.Applied)
        assert raw.zscore(k, b"a") == 10 and raw.pttl(k) > 300_000
        r = w(sess, ZsetSetScore(k, b"a", b"1.5", b"11"))                  # stale loaded score
        assert isinstance(r, wr.Conflict) and float(r.current) == 10 and raw.zscore(k, b"a") == 10
        assert isinstance(w(sess, ZsetSetScore(k, b"a", b"10", b"inf")), wr.Applied) and raw.zscore(k, b"a") == float("inf")
        assert isinstance(w(sess, ZsetRemove(k, b"b", b"3")), wr.Conflict) and raw.zscore(k, b"b") == 2
        assert w(sess, ZsetRemove(k, b"b", b"2")).left == 2
        assert isinstance(w(sess, ZsetRemove(k, b"b", b"2")), wr.FieldMissing)
        assert isinstance(w(sess, ZsetSetScore(k, b"zz", b"1", b"2")), wr.FieldMissing)
        raw.delete(k)
        assert isinstance(w(sess, ZsetSetScore(k, b"a", b"1", b"2")), wr.Missing)
    finally:
        raw.delete(k)


def test_zset_remove_last_member_removes_the_key(sess, raw, prefix):
    k = prefix + b"z:last"
    raw.zadd(k, {b"only": 7})
    try:
        r = w(sess, ZsetRemove(k, b"only", b"7"))
        assert isinstance(r, wr.Deleted) and r.left == 0 and not raw.exists(k)
    finally:
        raw.delete(k)


def test_create_set_and_zset_are_all_or_nothing(sess, raw, prefix):
    ks, kz = prefix + b"s:new", prefix + b"z:new"
    try:
        assert isinstance(w(sess, CreateSet(ks, (b"a", b"\xff"), 90_000)), wr.Applied)
        assert raw.smembers(ks) == {b"a", b"\xff"} and 80_000 < raw.pttl(ks) <= 90_000
        assert isinstance(w(sess, CreateSet(ks, (b"zz",))), wr.Exists) and raw.scard(ks) == 2
        assert isinstance(w(sess, CreateZset(kz, ((b"m", b"1.25"), (b"n", b"-inf")))), wr.Applied)
        assert raw.zrange(kz, 0, -1, withscores=True) == [(b"n", float("-inf")), (b"m", 1.25)] and raw.pttl(kz) == -1
        assert isinstance(w(sess, CreateZset(kz, ((b"m", b"5"),))), wr.Exists) and raw.zscore(kz, b"m") == 1.25
        raw.set(prefix + b"s:str", b"v")
        assert isinstance(w(sess, CreateSet(prefix + b"s:str", (b"a",))), wr.Exists)
    finally:
        raw.delete(ks, kz, prefix + b"s:str")


def test_validation():
    assert score_problem(b"1.5") == "" and score_problem(b"-inf") == "" and score_problem(b"1e3") == ""
    assert score_problem(b"nan") and score_problem(b"abc") and score_problem(b"") and score_problem("١".encode())
    for bad in (lambda: ZsetAdd(b"k", b"m", b"nan"), lambda: ZsetSetScore(b"k", b"m", b"1", b"x"),
                lambda: CreateZset(b"k", ((b"m", b"x"),)), lambda: CreateZset(b"k", ((b"m", b"1"), (b"m", b"2"))),
                lambda: CreateSet(b"k", ()), lambda: CreateSet(b"k", (b"a", b"a")), lambda: SetAdd("k", b"m")):
        with pytest.raises((ValueError, TypeError)):
            bad()


@pytest.mark.parametrize("cmdf,setup,expect", [
    (lambda k: SetAdd(k, b"m"), {b"m"}, "matches_new"),
    (lambda k: SetAdd(k, b"m"), {b"o"}, "matches_old"),
    (lambda k: SetRemove(k, b"m"), {b"o"}, "matches_new"),
    (lambda k: SetRemove(k, b"m"), {b"m", b"o"}, "matches_old"),
    (lambda k: ZsetAdd(k, b"m", b"2"), {b"m": 2}, "matches_new"),
    (lambda k: ZsetAdd(k, b"m", b"2"), {b"m": 3}, "different"),
    (lambda k: ZsetAdd(k, b"m", b"2"), {b"o": 3}, "matches_old"),
    (lambda k: ZsetSetScore(k, b"m", b"1", b"2"), {b"m": 2}, "matches_new"),
    (lambda k: ZsetSetScore(k, b"m", b"1", b"2"), {b"m": 1}, "matches_old"),
    (lambda k: ZsetSetScore(k, b"m", b"1", b"2"), {b"m": 5}, "different"),
    (lambda k: ZsetRemove(k, b"m", b"1"), {b"o": 5}, "matches_new"),
    (lambda k: ZsetRemove(k, b"m", b"1"), {b"m": 1}, "matches_old"),
    (lambda k: CreateSet(k, (b"a", b"b")), {b"a", b"b"}, "matches_new"),
    (lambda k: CreateSet(k, (b"a", b"b")), {b"a"}, "different"),
    (lambda k: CreateZset(k, ((b"a", b"1"),)), {b"a": 1}, "matches_new"),
    (lambda k: CreateZset(k, ((b"a", b"1"),)), {b"a": 2}, "different"),
    (lambda k: CreateZset(k, ((b"a", b"1"),)), None, "matches_old"),
])
def test_verify_after_an_unknown_outcome(sess, raw, prefix, proxy, cmdf, setup, expect):
    k = prefix + b"v:" + str(id(cmdf)).encode()
    cmd = cmdf(k)
    raw.delete(k)
    if setup:
        (raw.sadd(k, *setup) if isinstance(setup, set) else raw.zadd(k, setup))
    try:
        sess.ledger.mark_unknown(5, cmd)
        m = proxy.mark()
        assert sess.verify(5).result(TIMEOUT) == expect
        assert not ({b"SADD", b"SREM", b"ZADD", b"ZREM", b"EVALSHA", b"EVAL", b"DEL"} & set(proxy.names(m)))
    finally:
        raw.delete(k)


def test_lost_reply_never_replays_a_zset_write(sess, raw, prefix, proxy):
    k = prefix + b"z:lost"
    raw.zadd(k, {b"m": 1})
    try:
        w(sess, ZsetSetScore(k, b"m", b"1", b"1"))                          # warm the script cache
        m = proxy.mark()
        proxy.arm(lambda c: c[0].upper() == b"EVALSHA" and c[3] == k, "drop")
        r = w(sess, ZsetSetScore(k, b"m", b"1", b"2"))
        assert isinstance(r, wr.OutcomeUnknown)
        wait_for(lambda: raw.zscore(k, b"m") == 2, what="server applied")
        assert proxy.names(m).count(b"EVALSHA") == 1 and b"EVAL" not in proxy.names(m)
    finally:
        raw.delete(k)


def test_plans_are_exact_and_explained():
    for cmd, destructive in [(SetAdd(b"k", b"m"), False), (SetRemove(b"k", b"m"), True),
                             (ZsetAdd(b"k", b"m", b"1"), False), (ZsetSetScore(b"k", b"m", b"1", b"2"), False),
                             (ZsetRemove(b"k", b"m", b"1"), True), (CreateSet(b"k", (b"a",)), False),
                             (CreateZset(b"k", ((b"a", b"1"),), 5000), False)]:
        p = plan(cmd)
        assert len(p.steps) == 1 and p.steps[0][0] == b"EVALSHA" and p.destructive is destructive and p.note
