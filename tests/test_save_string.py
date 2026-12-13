"""R2-B: compare-and-set string save on a real server (ADR-0020, FR-STR-002..006, FR-TXN-003).
Port 6391 via the chaos proxy only; db 15; unique key prefix; only our keys are deleted."""
import threading

import pytest

from kelid.domain import write_results as wr
from kelid.domain.write_commands import SaveString, SetString, plan
from test_chaos_proxy import TIMEOUT, mk_session, prefix, proxy, raw, wait_for   # noqa: F401


def kk(prefix, n):
    return prefix + b"s:" + n.encode()


@pytest.fixture
def sess(proxy):
    s, _, _ = mk_session(proxy)
    s.connect().result(TIMEOUT)
    s.set_write_enabled(True).result(TIMEOUT)
    yield s
    s.close()


def save(s, k, loaded, new):
    return s.write(SaveString(k, loaded, new)).result(TIMEOUT)


def test_save_replaces_the_value_and_keeps_the_ttl(sess, raw, prefix):
    k = kk(prefix, "ttl")
    raw.set(k, b"old", px=300_000)
    try:
        r = save(sess, k, b"old", b"new")
        assert isinstance(r, wr.Applied) and raw.get(k) == b"new"
        assert 297_000 <= raw.pttl(k) <= 300_000                       # FR-STR-003: within 2 s of before
        raw.set(k, b"x")
        assert isinstance(save(sess, k, b"x", b"y"), wr.Applied) and raw.pttl(k) == -1    # no TTL stays none
    finally:
        raw.delete(k)


def test_conflict_when_another_client_changed_it(sess, raw, prefix):
    k = kk(prefix, "conflict")
    raw.set(k, b"loaded")
    try:
        raw.set(k, b"someone else")
        r = save(sess, k, b"loaded", b"mine")
        assert isinstance(r, wr.Conflict) and r.current == b"someone else"
        assert raw.get(k) == b"someone else"
        again = save(sess, k, r.current, b"mine")                       # overwrite = a new compare against the current
        assert isinstance(again, wr.Applied) and raw.get(k) == b"mine"
    finally:
        raw.delete(k)


def test_same_value_written_by_another_client_is_not_a_conflict(sess, raw, prefix):
    k = kk(prefix, "same")
    raw.set(k, b"v")
    try:
        raw.set(k, b"v")                                                # touched, equal
        assert isinstance(save(sess, k, b"v", b"w"), wr.Applied)
    finally:
        raw.delete(k)


def test_missing_key_is_never_recreated_silently(sess, raw, prefix):
    k = kk(prefix, "missing")
    r = save(sess, k, b"gone", b"x")
    assert isinstance(r, wr.Missing) and raw.exists(k) == 0
    c = sess.write(SetString(k, b"x", "create")).result(TIMEOUT)          # only an explicit re-create writes
    assert isinstance(c, wr.Applied)
    raw.delete(k)


def test_changed_type_writes_nothing(sess, raw, prefix):
    k = kk(prefix, "type")
    raw.hset(k, "f", "v")
    try:
        r = save(sess, k, b"v", b"x")
        assert isinstance(r, wr.WrongType) and r.actual == "hash" and raw.type(k) == b"hash"
    finally:
        raw.delete(k)


def test_bytes_are_exact(sess, raw, prefix):
    k = kk(prefix, "bytes")
    cases = [bytes(range(256)), "سلام‌٣".encode(), b"\xff\xfe\x00\x00", "é".encode(), "é".encode("utf-16"),
             b"", b"a" * 1_000_000]
    try:
        raw.set(k, b"start")
        cur = b"start"
        for v in cases:
            assert isinstance(save(sess, k, cur, v), wr.Applied), v[:10]
            assert raw.get(k) == v
            cur = v
        nfc, nfd = "é".encode(), "é".encode()
        assert isinstance(save(sess, k, cur, nfd), wr.Applied) and raw.get(k) == nfd      # no normalization
        assert nfc != nfd
    finally:
        raw.delete(k)


def test_noscript_is_answered_with_the_pinned_body_and_nothing_else(sess, raw, prefix, proxy):
    k = kk(prefix, "noscript")
    raw.set(k, b"a")
    try:
        raw.script_flush()                                              # throwaway server only
        m = proxy.mark()
        assert isinstance(save(sess, k, b"a", b"b"), wr.Applied)
        names = proxy.names(m)
        assert names.count(b"EVALSHA") == 1 and names.count(b"EVAL") == 1
        m = proxy.mark()
        assert isinstance(save(sess, k, b"b", b"c"), wr.Applied)
        assert b"EVAL" not in proxy.names(m)                            # cached now: digest only
    finally:
        raw.delete(k)


def test_zero_lost_updates_under_concurrent_writers(sess, raw, prefix):
    """FR-TXN-003: read-modify-write through compare-and-set against a racing raw writer; every increment survives."""
    k = kk(prefix, "counter")
    raw.set(k, b"0")
    applied, raw_incs, stop = [0], [0], threading.Event()

    def racer():
        import redis as r
        c = r.Redis(host=raw.connection_pool.connection_kwargs["host"], port=raw.connection_pool.connection_kwargs["port"], db=15)
        while not stop.is_set() and raw_incs[0] < 150:
            c.incr(k)
            raw_incs[0] += 1
        c.close()

    t = threading.Thread(target=racer)
    t.start()
    try:
        while applied[0] < 150:
            cur = raw.get(k)
            r = save(sess, k, cur, str(int(cur) + 1).encode())
            if isinstance(r, wr.Applied):
                applied[0] += 1
            else:
                assert isinstance(r, wr.Conflict)
    finally:
        stop.set()
        t.join(10)
    try:
        assert int(raw.get(k)) == applied[0] + raw_incs[0]
    finally:
        raw.delete(k)


def test_lost_reply_is_unknown_and_verify_tells_applied(sess, raw, prefix, proxy):
    k = kk(prefix, "unknown")
    raw.set(k, b"before")
    try:
        sess.write(SaveString(k, b"before", b"before")).result(TIMEOUT)    # warm the script cache: next call is one EVALSHA
        m = proxy.mark()
        proxy.arm(lambda c: c[0].upper() == b"EVALSHA" and c[3] == k, "drop")
        r = save(sess, k, b"before", b"after")
        assert isinstance(r, wr.OutcomeUnknown)
        wait_for(lambda: raw.get(k) == b"after", what="server applied")
        assert proxy.names(m).count(b"EVALSHA") == 1 and b"EVAL" not in proxy.names(m)     # never replayed
        assert r.op_id in sess.ledger.pending()
    finally:
        raw.delete(k)


def test_plan_shows_the_script_and_explains_it():
    p = plan(SaveString(b"k", b"old", b"new"))
    assert p.steps[0][0] == b"EVALSHA" and p.steps[0][3:] == (b"k", p.steps[0][4], b"new") and "KEEPTTL" in p.note
