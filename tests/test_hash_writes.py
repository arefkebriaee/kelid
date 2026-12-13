"""R2-C: hash field add / edit / delete and hash create on a real server (FR-HSH-002, -003, -005, FR-KEY-024, FR-TXN-003).
Port 6391 via the chaos proxy only; db 15; unique key prefix."""
import threading

import pytest

from kelid.domain import write_results as wr
from kelid.domain.write_commands import CreateHash, HashDelField, HashSetField, plan
from test_chaos_proxy import TIMEOUT, mk_session, prefix, proxy, raw, wait_for   # noqa: F401


def kk(prefix, n):
    return prefix + b"h:" + n.encode()


@pytest.fixture
def sess(proxy):
    s, _, _ = mk_session(proxy)
    s.connect().result(TIMEOUT)
    s.set_write_enabled(True).result(TIMEOUT)
    yield s
    s.close()


def w(s, cmd):
    return s.write(cmd).result(TIMEOUT)


def test_edit_changes_one_field_and_keeps_the_rest_and_the_ttl(sess, raw, prefix):
    k = kk(prefix, "edit")
    raw.hset(k, mapping={b"a": b"1", b"b": b"2", b"c": "سلام".encode()})
    raw.pexpire(k, 300_000)
    try:
        assert isinstance(w(sess, HashSetField(k, b"a", b"1", b"one\x00\xff")), wr.Applied)
        assert raw.hgetall(k) == {b"a": b"one\x00\xff", b"b": b"2", b"c": "سلام".encode()}
        assert 297_000 <= raw.pttl(k) <= 300_000
    finally:
        raw.delete(k)


def test_edit_conflicts_when_the_field_changed_and_not_when_only_touched(sess, raw, prefix):
    k = kk(prefix, "conflict")
    raw.hset(k, mapping={b"f": b"v", b"g": b"x"})
    try:
        raw.hset(k, b"g", b"y")                                          # another field changed: no conflict for f
        assert isinstance(w(sess, HashSetField(k, b"f", b"v", b"v2")), wr.Applied)
        raw.hset(k, b"f", b"theirs")
        r = w(sess, HashSetField(k, b"f", b"v2", b"mine"))
        assert isinstance(r, wr.Conflict) and r.current == b"theirs" and raw.hget(k, b"f") == b"theirs"
        raw.hset(k, b"f", b"theirs")                                     # equal value written again: still fine
        assert isinstance(w(sess, HashSetField(k, b"f", b"theirs", b"mine")), wr.Applied)
    finally:
        raw.delete(k)


def test_add_refuses_an_existing_field_and_adds_a_new_one(sess, raw, prefix):
    k = kk(prefix, "add")
    raw.hset(k, b"a", b"1")
    try:
        r = w(sess, HashSetField(k, b"a", None, b"2"))
        assert isinstance(r, wr.Conflict) and r.current == b"1" and raw.hget(k, b"a") == b"1"
        assert isinstance(w(sess, HashSetField(k, b"new", None, b"v")), wr.Applied)
        assert raw.hget(k, b"new") == b"v" and raw.hlen(k) == 2
    finally:
        raw.delete(k)


def test_field_removed_key_gone_and_type_changed(sess, raw, prefix):
    k = kk(prefix, "gone")
    raw.hset(k, b"a", b"1")
    try:
        raw.hdel(k, b"zzz")
        raw.hset(k, b"other", b"o")
        raw.hdel(k, b"a")
        assert isinstance(w(sess, HashSetField(k, b"a", b"1", b"x")), wr.FieldMissing) and raw.hexists(k, b"a") == 0
        raw.delete(k)
        assert isinstance(w(sess, HashSetField(k, b"a", b"1", b"x")), wr.Missing) and raw.exists(k) == 0
        raw.set(k, b"str")
        r = w(sess, HashSetField(k, b"a", b"1", b"x"))
        assert isinstance(r, wr.WrongType) and r.actual == "string" and raw.get(k) == b"str"
    finally:
        raw.delete(k)


def test_delete_field_and_last_field_removes_the_key(sess, raw, prefix):
    k = kk(prefix, "del")
    raw.hset(k, mapping={b"a": b"1", b"b": b"2"})
    try:
        r = w(sess, HashDelField(k, b"a", b"1"))
        assert isinstance(r, wr.Deleted) and r.left == 1 and raw.hgetall(k) == {b"b": b"2"}
        r = w(sess, HashDelField(k, b"b", b"2"))
        assert isinstance(r, wr.Deleted) and r.left == 0 and raw.exists(k) == 0
        raw.hset(k, b"a", b"1")
        raw.hset(k, b"a", b"changed")
        r = w(sess, HashDelField(k, b"a", b"1"))
        assert isinstance(r, wr.Conflict) and raw.hget(k, b"a") == b"changed"        # not deleted
        raw.hdel(k, b"a"); raw.hset(k, b"z", b"z")
        assert isinstance(w(sess, HashDelField(k, b"a", b"changed")), wr.FieldMissing)
    finally:
        raw.delete(k)


def test_create_hash_is_all_or_nothing_and_refuses_existing_keys(sess, raw, prefix):
    k = kk(prefix, "create")
    try:
        fields = ((b"name", "سلام‌".encode()), (b"bin\x00", bytes(range(256))), (b"empty", b""))
        assert isinstance(w(sess, CreateHash(k, fields, 90_000)), wr.Applied)
        assert raw.hgetall(k) == dict(fields) and 80_000 < raw.pttl(k) <= 90_000
        again = w(sess, CreateHash(k, ((b"x", b"y"),)))
        assert isinstance(again, wr.Exists) and raw.hgetall(k) == dict(fields)
        raw.delete(k)
        raw.set(k, b"a string")
        assert isinstance(w(sess, CreateHash(k, ((b"x", b"y"),))), wr.Exists) and raw.get(k) == b"a string"
        raw.delete(k)
        assert isinstance(w(sess, CreateHash(k, ((b"x", b"y"),))), wr.Applied) and raw.pttl(k) == -1
    finally:
        raw.delete(k)


def test_create_hash_validation():
    with pytest.raises(ValueError):
        CreateHash(b"k", ())
    with pytest.raises(ValueError):
        CreateHash(b"k", ((b"a", b"1"), (b"a", b"2")))
    with pytest.raises(TypeError):
        CreateHash(b"k", (("a", b"1"),))


def test_read_only_session_sends_nothing(proxy, raw, prefix):
    s, _, _ = mk_session(proxy)
    k = kk(prefix, "ro")
    try:
        s.connect().result(TIMEOUT)
        m = proxy.mark()
        for cmd in (CreateHash(k, ((b"a", b"1"),)), HashSetField(k, b"a", None, b"1"), HashDelField(k, b"a", b"1")):
            assert isinstance(s.write(cmd).result(TIMEOUT), wr.NotSent)
        assert b"EVALSHA" not in proxy.names(m) and b"EVAL" not in proxy.names(m) and raw.exists(k) == 0
    finally:
        s.close()


def test_no_lost_updates_per_field_under_a_racing_writer(sess, raw, prefix):
    """FR-TXN-003: read-modify-write of one hash field through compare-and-set, racing a raw HINCRBY on the same field."""
    k = kk(prefix, "race")
    raw.hset(k, mapping={b"n": b"0", b"keep": b"k"})
    applied, incs, stop = [0], [0], threading.Event()

    def racer():
        import redis as r
        kw = raw.connection_pool.connection_kwargs
        c = r.Redis(host=kw["host"], port=kw["port"], db=15)
        while not stop.is_set() and incs[0] < 120:
            c.hincrby(k, b"n", 1)
            incs[0] += 1
        c.close()

    t = threading.Thread(target=racer)
    t.start()
    try:
        while applied[0] < 120:
            cur = raw.hget(k, b"n")
            r = w(sess, HashSetField(k, b"n", cur, str(int(cur) + 1).encode()))
            if isinstance(r, wr.Applied):
                applied[0] += 1
            else:
                assert isinstance(r, wr.Conflict)
    finally:
        stop.set()
        t.join(10)
    try:
        assert int(raw.hget(k, b"n")) == applied[0] + incs[0] and raw.hget(k, b"keep") == b"k"
    finally:
        raw.delete(k)


@pytest.mark.parametrize("cmdf,setup,expect", [
    (lambda k: HashSetField(k, b"f", b"old", b"new"), {b"f": b"new"}, "matches_new"),
    (lambda k: HashSetField(k, b"f", b"old", b"new"), {b"f": b"old"}, "matches_old"),
    (lambda k: HashSetField(k, b"f", b"old", b"new"), {b"f": b"third"}, "different"),
    (lambda k: HashDelField(k, b"f", b"old"), {b"g": b"1"}, "matches_new"),
    (lambda k: HashDelField(k, b"f", b"old"), {b"f": b"old"}, "matches_old"),
    (lambda k: CreateHash(k, ((b"f", b"v"),)), {b"f": b"v"}, "matches_new"),
    (lambda k: CreateHash(k, ((b"f", b"v"),)), {b"f": b"other"}, "different"),
    (lambda k: CreateHash(k, ((b"f", b"v"),)), None, "matches_old"),
])
def test_verify_after_an_unknown_outcome(sess, raw, prefix, proxy, cmdf, setup, expect):
    k = kk(prefix, "verify")
    raw.delete(k)
    if setup:
        raw.hset(k, mapping=setup)
    try:
        sess.ledger.mark_unknown(3, cmdf(k))
        m = proxy.mark()
        assert sess.verify(3).result(TIMEOUT) == expect
        assert not ({b"HSET", b"HDEL", b"EVALSHA", b"EVAL", b"DEL"} & set(proxy.names(m)))
    finally:
        raw.delete(k)


def test_lost_reply_never_replays_a_hash_write(sess, raw, prefix, proxy):
    k = kk(prefix, "lost")
    raw.hset(k, b"f", b"a")
    try:
        w(sess, HashSetField(k, b"f", b"a", b"a"))                       # warm the script cache
        m = proxy.mark()
        proxy.arm(lambda c: c[0].upper() == b"EVALSHA" and c[3] == k, "drop")
        r = w(sess, HashSetField(k, b"f", b"a", b"b"))
        assert isinstance(r, wr.OutcomeUnknown)
        wait_for(lambda: raw.hget(k, b"f") == b"b", what="server applied")
        assert proxy.names(m).count(b"EVALSHA") == 1 and b"EVAL" not in proxy.names(m)
    finally:
        raw.delete(k)


def test_plans_are_exact_and_explained():
    p = plan(HashDelField(b"k", b"f", b"v"))
    assert p.destructive and p.steps[0][0] == b"EVALSHA" and "last field" in p.note
    assert "does not exist yet" in plan(HashSetField(b"k", b"f", None, b"v")).note
