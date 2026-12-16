"""NFR-REL-001, large values: a 100 MB string and 1M-member collections, read, edited, renamed, copied, deleted.

Slow and memory hungry, so it is opt-in: KELID_LARGE=1. Server: KELID_TEST_REDIS (default 127.0.0.1:6391, a throwaway),
db 15, one unique prefix, only our keys are deleted. The app's own limits are part of what is tested: a string is
never loaded past 16 MiB (FR-VAL-012) and the edit dialog refuses a value over 16 MiB, so for the 100 MB string
"round trip" means: correct size and chunks, no corruption by any key operation, and the edit at the 16 MiB cap.
"""
import hashlib
import os
import resource
import time

import pytest

from kelid.domain import write_results as wr
from kelid.domain.paging import PAGE_ROWS, Deduper
from kelid.domain.write_commands import (BulkDelete, HashSetField, KeyCopy, KeyRename, KeyTtl, ListSet, SaveString, SetAdd,
                                         SetRemove, ZsetSetScore)
from kelid.services.session import CHUNK, MAX_STRING_BYTES, MAX_STRING_VIEW
from test_chaos_proxy import TIMEOUT, mk_session, prefix, proxy, raw   # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("KELID_LARGE") != "1", reason="large values: set KELID_LARGE=1")

BIG = 100 * 1024 * 1024
N = 1_000_000
LONG = 600                                   # seconds one step may take


@pytest.fixture
def sess(proxy):
    s, _, _ = mk_session(proxy)
    s.profile.command_timeout = 120.0         # the suite's 1 s socket timeout is for fault tests; a 1M-member copy can take longer
    s.connect().result(TIMEOUT)
    yield s
    s.close()


def w(s, cmd):
    return s.write(cmd).result(LONG)


def ok(r):
    assert isinstance(r, (wr.Applied, wr.Deleted, wr.BulkDone)), r
    return r


def digest(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def note(msg: str) -> None:
    print(f"[large] {msg}  (peak RSS {rss_mb():.0f} MB)")


# ---- the 100 MB string ------------------------------------------------------------------------------------
def test_100mb_string_read_in_chunks_and_every_key_operation(sess, raw, prefix):
    k, k2, k3 = prefix + b"big:s", prefix + b"big:s:renamed", prefix + b"big:s:copy"
    data = os.urandom(BIG)
    want = digest(data)
    try:
        raw.set(k, data)
        d = sess.read_value(k, "string", -1).result(TIMEOUT)
        assert d.size == BIG and d.truncated and len(d.rows[0][0]) == MAX_STRING_BYTES and d.rows[0][0] == data[:MAX_STRING_BYTES]
        # the chunks the viewer loads, up to its 16 MiB cap, reassemble to the exact bytes
        t0, got = time.perf_counter(), b""
        while len(got) < MAX_STRING_VIEW:
            n = min(CHUNK, MAX_STRING_VIEW - len(got))
            got += sess.get_range(k, len(got), n).result(TIMEOUT)
        assert got == data[:MAX_STRING_VIEW]
        note(f"viewer chunks: 16 MiB in {time.perf_counter() - t0:.2f}s")
        # key operations never load the value into the app; the server moves it
        t0 = time.perf_counter()
        ok(w(sess, KeyRename(k, k2, "string", "nx")))
        assert not raw.exists(k) and digest(raw.get(k2)) == want
        note(f"rename 100 MB in {time.perf_counter() - t0:.2f}s")
        t0 = time.perf_counter()
        ok(w(sess, KeyCopy(k2, k3, "string", "nx", True)))
        assert digest(raw.get(k3)) == want and digest(raw.get(k2)) == want and raw.strlen(k3) == BIG
        note(f"duplicate 100 MB in {time.perf_counter() - t0:.2f}s")
        ok(w(sess, KeyTtl(k3, "string", "in", 600_000)))
        assert 0 < raw.pttl(k3) <= 600_000 and digest(raw.get(k3)) == want
        t0 = time.perf_counter()
        r = w(sess, BulkDelete((k2, k3), ("string", "string")))
        assert isinstance(r, wr.BulkDone) and r.deleted == 2 and not raw.exists(k2) and not raw.exists(k3)
        note(f"bulk delete 2 x 100 MB in {time.perf_counter() - t0:.2f}s")
    finally:
        raw.delete(k, k2, k3)


def test_string_edit_at_the_16_mib_cap_round_trips(sess, raw, prefix):
    k = prefix + b"big:s16"
    old = os.urandom(16 << 20)
    new = bytearray(old)
    new[0] ^= 0xFF
    new[-1] ^= 0xFF
    new = bytes(new)
    try:
        raw.set(k, old)
        t0 = time.perf_counter()
        ok(w(sess, SaveString(k, old, new)))
        assert digest(raw.get(k)) == digest(new)
        note(f"edit 16 MiB string in {time.perf_counter() - t0:.2f}s")
        stale = w(sess, SaveString(k, old, old))                                  # the loaded copy is stale now
        assert not isinstance(stale, wr.Applied) and raw.get(k) == new            # refused, nothing overwritten
    finally:
        raw.delete(k)


# ---- 1M-member collections --------------------------------------------------------------------------------------
def fill(raw, key, kind):
    pipe = raw.pipeline(transaction=False)
    for lo in range(0, N, 50_000):
        rng = range(lo, lo + 50_000)
        if kind == "hash":
            pipe.hset(key, mapping={b"f%07d" % i: b"v%07d" % i for i in rng})
        elif kind == "set":
            pipe.sadd(key, *[b"m%07d" % i for i in rng])
        elif kind == "zset":
            pipe.zadd(key, {b"m%07d" % i: float(i) for i in rng})
        else:
            pipe.rpush(key, *[b"e%07d" % i for i in rng])
        pipe.execute()


def page_all(sess, key, typ):
    rows, cur, seen = [], 0, Deduper()
    t0 = time.perf_counter()
    while cur is not None:
        p = sess.read_page(key, typ, cur, PAGE_ROWS, seen).result(LONG)
        rows += p.rows
        cur = p.next_cursor
    note(f"paged all {len(rows):,} {typ} rows in {time.perf_counter() - t0:.1f}s")
    return rows


@pytest.mark.parametrize("kind", ["hash", "set", "zset", "list"])
def test_1m_collection_pages_edits_copies_and_deletes(sess, raw, prefix, kind):
    k, k2, k3 = prefix + b"big:" + kind.encode(), prefix + b"big:2:" + kind.encode(), prefix + b"big:3:" + kind.encode()
    try:
        fill(raw, k, kind)
        card = {"hash": raw.hlen, "set": raw.scard, "zset": raw.zcard, "list": raw.llen}[kind]
        assert card(k) == N
        d = sess.read_value(k, kind, -1).result(TIMEOUT)
        assert d.size == N and 0 < len(d.rows) <= PAGE_ROWS * 2                      # the first view is bounded
        rows = page_all(sess, k, kind)
        first = [r[0] for r in rows]
        if kind == "list":
            assert len(rows) == N and [r[1] for r in rows[:3]] == [b"e0000000", b"e0000001", b"e0000002"]
            assert rows[-1][1] == b"e0999999"
        else:
            assert len(rows) == N and len(set(first)) == N                          # every member once, none lost
        # one edit in the middle of a million
        t0 = time.perf_counter()
        if kind == "hash":
            ok(w(sess, HashSetField(k, b"f0500000", b"v0500000", b"EDITED")))
            assert raw.hget(k, b"f0500000") == b"EDITED" and raw.hlen(k) == N
        elif kind == "set":
            ok(w(sess, SetAdd(k, b"new-member")))
            ok(w(sess, SetRemove(k, b"m0500000")))
            assert raw.sismember(k, b"new-member") and not raw.sismember(k, b"m0500000") and raw.scard(k) == N
        elif kind == "zset":
            ok(w(sess, ZsetSetScore(k, b"m0500000", b"500000", b"-1")))
            assert raw.zscore(k, b"m0500000") == -1.0 and raw.zcard(k) == N
        else:
            ok(w(sess, ListSet(k, 500_000, N, b"e0500000", b"EDITED")))
            assert raw.lindex(k, 500_000) == b"EDITED" and raw.llen(k) == N
        note(f"{kind}: one edit in {time.perf_counter() - t0:.3f}s")
        t0 = time.perf_counter()
        ok(w(sess, KeyCopy(k, k2, kind, "nx", True)))
        assert card(k2) == N and card(k) == N
        note(f"{kind}: duplicate 1M members in {time.perf_counter() - t0:.2f}s")
        ok(w(sess, KeyRename(k2, k3, kind, "nx")))
        assert card(k3) == N and not raw.exists(k2)
        t0 = time.perf_counter()
        r = w(sess, BulkDelete((k, k3), (kind, kind)))
        assert isinstance(r, wr.BulkDone) and r.deleted == 2 and not raw.exists(k) and not raw.exists(k3)
        note(f"{kind}: bulk delete 2 x 1M in {time.perf_counter() - t0:.2f}s")
    finally:
        raw.delete(k, k2, k3)
