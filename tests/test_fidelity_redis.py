"""Read-fidelity against a REAL server: bytes written by the test == bytes read through Kelid's Session.

Server: KELID_TEST_REDIS (host:port, default 127.0.0.1:6391), db 15. It must be a throwaway,
loopback-only instance: the module refuses any other host and port 6379. Every key this module
creates carries the unique prefix kelid:fid:<uuid>: and only those keys are ever deleted.
The module skips cleanly when the server is unreachable.
"""
from __future__ import annotations

import os
import random
import socket
import time
import uuid
from concurrent.futures import Future

import pytest

redis = pytest.importorskip("redis")

from kelid.domain.decoders import escape_bytes
from kelid.domain.paging import PAGE_ROWS, Deduper
from kelid.domain.profile import ConnectionProfile
from kelid.services.command_gate import CommandNotAllowed
from kelid.services.session import CHUNK, MAX_STRING_BYTES, Session
from kelid.ui.value_panel_presenter import ValuePanelPresenter

ADDR = os.environ.get("KELID_TEST_REDIS", "127.0.0.1:6391")
HOST, _, _PORT = ADDR.rpartition(":")
PORT = int(_PORT or 0)
DB = 15
TIMEOUT = 20


def _reachable() -> bool:
    if HOST not in ("127.0.0.1", "localhost", "::1") or PORT in (0, 6379):
        return False                        # safety: loopback only, never the default Redis port
    try:
        with socket.create_connection((HOST, PORT), timeout=1.0) as s:
            s.settimeout(1.0)
            s.sendall(b"PING\r\n")
            return s.recv(16).startswith(b"+PONG")
    except OSError:
        return False


if not _reachable():
    pytest.skip(f"throwaway Redis/Valkey at {ADDR} is not reachable (or not loopback)", allow_module_level=True)


# ---------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def prefix():
    return f"kelid:fid:{uuid.uuid4().hex}:".encode()


@pytest.fixture(scope="module")
def raw(prefix):
    """Plain client used only to write test data and to read the server's own view; RESP2, db 15."""
    c = redis.Redis(host=HOST, port=PORT, db=DB, protocol=2, socket_timeout=10)
    owned: list[bytes] = []

    class Owned:
        client = c
        owned_keys = owned

        def key(self, name: str | bytes) -> bytes:
            # unique per call: the RESP2 and RESP3 parametrisations must never share (or append to) a key
            k = prefix + b"%d:" % len(owned) + (name if isinstance(name, bytes) else name.encode())
            owned.append(k)
            return k

    yield Owned()
    try:                                     # delete ONLY what this module created
        stale = list(c.scan_iter(match=prefix + b"*", count=1000))
        for k in stale + owned:
            assert k.startswith(prefix)
        if stale + owned:
            c.delete(*set(stale + owned))
    finally:
        c.close()


@pytest.fixture(scope="module", params=["2", "3"], ids=["resp2", "resp3"])
def sess(request):
    s = Session(ConnectionProfile(name="fid", host=HOST, port=PORT, db=DB, resp=request.param,
                                  connect_timeout=3, command_timeout=10), lambda: None)
    s.gate.set_write_enabled(False)        # these tests prove the read-only form of the gate (sessions are writable by default)
    info = s.connect().result(TIMEOUT)
    assert info.db == DB and info.protocol == int(request.param)
    yield s
    s.close()


def wait_for(cond, timeout=TIMEOUT, what="condition"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


def read_string(sess: Session, key: bytes, size: int) -> bytes:
    """Mimic the value panel: chunked GETRANGE until `size` bytes are loaded."""
    out = b""
    while len(out) < size:
        out += sess.get_range(key, len(out), min(CHUNK, size - len(out))).result(TIMEOUT)
    return out


def read_all_rows(sess: Session, key: bytes, typ: str) -> list[list[bytes]]:
    seen, rows, cursor = Deduper(), [], 0
    while cursor is not None:
        page = sess.read_page(key, typ, cursor, PAGE_ROWS, seen).result(TIMEOUT)
        rows += page.rows
        cursor = page.next_cursor
    return rows


# ---------------------------------------------------------------------------------------------
# strings
# ---------------------------------------------------------------------------------------------
PERSIAN = "سلام دنیا، این یک آزمایش است ۱۲۳ ‌می‌خواهم".encode()
STRINGS = {
    "empty": b"",
    "all_bytes": bytes(range(256)),
    "invalid_utf8": b"ok\xff\xfe\xc3(\xf0\x28\x8c\xbc tail",
    "nul_inside": b"a\x00b\x00\x00c",
    "persian": PERSIAN,
    "bidi_zw": "a‮b​⁦c﻿".encode(),
    "crlf": b"line1\r\nline2\rline3\n",
    "markup": b"<b>x</b><img src=x onerror=alert(1)>",
    "utf16_like": "hello".encode("utf-16-le"),
}


@pytest.mark.parametrize("name", list(STRINGS))
def test_string_bytes_round_trip(sess, raw, name):
    data = STRINGS[name]
    k = raw.key(f"str:{name}")
    raw.client.set(k, data)
    head = sess.open_value(k).result(TIMEOUT)
    assert (head.type, head.size, head.ttl) == ("string", len(data), -1)
    assert read_string(sess, k, head.size) == data
    vd = sess.read_value(k, "string", -1).result(TIMEOUT)
    assert not vd.missing and vd.size == len(data) and not vd.truncated
    assert vd.rows == [[data]]
    assert raw.client.get(k) == data                         # the read left the stored bytes untouched


def test_string_5mib_chunked_is_byte_identical(sess, raw):
    rnd = random.Random(1234)
    data = rnd.randbytes(5 * 1024 * 1024)                      # deterministic, incompressible, contains every byte
    k = raw.key("str:5mib")
    raw.client.set(k, data)
    head = sess.open_value(k).result(TIMEOUT)
    assert head.size == len(data) > CHUNK                      # needs more than one chunk
    got = read_string(sess, k, head.size)
    assert len(got) == len(data) and got == data


def test_string_chunk_boundaries_do_not_lose_or_duplicate_bytes(sess, raw):
    data = bytes(i % 251 for i in range(CHUNK + 17))
    k = raw.key("str:boundary")
    raw.client.set(k, data)
    a = sess.get_range(k, 0, CHUNK).result(TIMEOUT)
    b = sess.get_range(k, CHUNK, 17).result(TIMEOUT)
    assert a + b == data and len(b) == 17


def test_read_value_caps_big_string_and_marks_truncated(sess, raw):
    data = random.Random(7).randbytes(MAX_STRING_BYTES + 1000)
    k = raw.key("str:over_cap")
    raw.client.set(k, data)
    vd = sess.read_value(k, "string", -1).result(TIMEOUT)
    assert vd.truncated and vd.size == len(data)
    assert vd.rows[0][0] == data[:MAX_STRING_BYTES]


def test_missing_key_reports_none_and_missing(sess, raw):
    k = raw.key("nope")
    assert raw.client.exists(k) == 0
    head = sess.open_value(k).result(TIMEOUT)
    assert head.type == "none" and head.ttl == -2
    assert sess.read_value(k, "string", -1).result(TIMEOUT).missing


def test_ttl_is_reported_and_reading_does_not_touch_it(sess, raw):
    k = raw.key("str:ttl")
    raw.client.set(k, b"v", ex=3000)
    head = sess.open_value(k).result(TIMEOUT)
    assert 2990 <= head.ttl <= 3000
    sess.read_value(k, "string", head.ttl).result(TIMEOUT)
    assert 2990 <= raw.client.ttl(k) <= 3000


# ---------------------------------------------------------------------------------------------
# collections
# ---------------------------------------------------------------------------------------------
BIN = [b"\x00", b"\xff\xfe", b"a\x00b", PERSIAN, "کلید".encode(), b"", b"<b>", b"\n\r\t", bytes(range(256)),
       "é".encode(), "é".encode(), b"\x80\x81"]


def test_hash_binary_fields_and_values_round_trip(sess, raw):
    k = raw.key("hash:bin")
    expected = {f: (v + b"|v") for f, v in zip(BIN, reversed(BIN))}
    expected[b"empty-value"] = b""
    raw.client.hset(k, mapping=expected)
    head = sess.open_value(k).result(TIMEOUT)
    assert (head.type, head.size) == ("hash", len(expected))
    rows = read_all_rows(sess, k, "hash")
    assert {r[0]: r[1] for r in rows} == expected and len(rows) == len(expected)
    vd = sess.read_value(k, "hash", -1).result(TIMEOUT)
    assert {r[0]: r[1] for r in vd.rows} == expected


def test_hash_larger_than_a_page_is_read_exactly_once_each(sess, raw):
    n = PAGE_ROWS * 2 + 123
    k = raw.key("hash:big")
    raw.client.hset(k, mapping={f"f{i:05d}".encode() + b"\xff": f"v{i}".encode() for i in range(n)})
    rows = read_all_rows(sess, k, "hash")
    assert len(rows) == n and len({r[0] for r in rows}) == n
    assert {r[0]: r[1] for r in rows}[b"f00007\xff"] == b"v7"


def test_list_order_and_binary_items(sess, raw):
    k = raw.key("list:bin")
    items = BIN + [b"dup", b"dup"]
    raw.client.rpush(k, *items)
    head = sess.open_value(k).result(TIMEOUT)
    assert (head.type, head.size) == ("list", len(items))
    rows = read_all_rows(sess, k, "list")
    assert [r[1] for r in rows] == items                       # order and duplicates preserved
    assert [r[0] for r in rows] == [str(i).encode() for i in range(len(items))]
    vd = sess.read_value(k, "list", -1).result(TIMEOUT)
    assert [r[1] for r in vd.rows] == items


def test_list_longer_than_a_page_pages_without_gaps(sess, raw):
    n = PAGE_ROWS + 77
    k = raw.key("list:big")
    items = [f"i{i}".encode() for i in range(n)]
    raw.client.rpush(k, *items)
    assert [r[1] for r in read_all_rows(sess, k, "list")] == items


def test_set_binary_members(sess, raw):
    k = raw.key("set:bin")
    raw.client.sadd(k, *BIN)
    head = sess.open_value(k).result(TIMEOUT)
    assert (head.type, head.size) == ("set", len(set(BIN)))
    rows = read_all_rows(sess, k, "set")
    assert sorted(r[0] for r in rows) == sorted(set(BIN)) and len(rows) == len(set(BIN))


def test_zset_binary_members_and_scores_match_the_servers_own_text(sess, raw):
    k = raw.key("zset:bin")
    scores = [0, 1, -1, 1.5, 0.1, 2.675, 1e20, -1e-7, 123456789.123456789, float("inf"), float("-inf"), 3]
    mapping = {m: s for m, s in zip(BIN, scores)}
    raw.client.zadd(k, mapping)
    head = sess.open_value(k).result(TIMEOUT)
    assert (head.type, head.size) == ("zset", len(mapping))
    # what the server itself prints (RESP2 text), independent of Kelid
    want = {m: s for m, s in raw.client.zrange(k, 0, -1, withscores=True)}
    want_text = {m: sc for m, sc in _raw_scores(raw.client, k).items()}
    rows = read_all_rows(sess, k, "zset")
    assert {r[0] for r in rows} == set(mapping) and len(rows) == len(mapping)
    vd = sess.read_value(k, "zset", -1).result(TIMEOUT)
    for got in (rows, vd.rows):
        assert {r[0] for r in got} == set(mapping)
        for r in got:                                           # numerically exact in both protocols
            assert float(r[1]) == want[r[0]], (r, want[r[0]])
        if sess.info.protocol == 2:                             # RESP2: the server's own text, verbatim
            assert {r[0]: r[1] for r in got} == want_text
        else:                                                   # RESP3 doubles: shortest round-trip text
            for r in got:
                assert float(r[1]) == float(want_text[r[0]]) and r[1] == repr_score(float(r[1]))


def repr_score(x: float) -> bytes:
    from kelid.domain.paging import format_score
    return format_score(x)


def _raw_scores(client: "redis.Redis", key: bytes) -> dict[bytes, bytes]:
    flat = client.execute_command("ZRANGE", key, 0, -1, "WITHSCORES")
    return {flat[i]: flat[i + 1] for i in range(0, len(flat), 2)}


def test_zset_order_is_by_score_then_member(sess, raw):
    k = raw.key("zset:order")
    raw.client.zadd(k, {b"b": 1, b"a": 1, b"c": 0})
    rows = read_all_rows(sess, k, "zset")
    assert [r[0] for r in rows] == [b"c", b"a", b"b"]


def test_empty_collection_key_does_not_exist(sess, raw):
    k = raw.key("hash:gone")
    raw.client.hset(k, "f", "v")
    raw.client.hdel(k, "f")                                    # the server deletes empty hashes
    assert sess.open_value(k).result(TIMEOUT).type == "none"


def test_unsupported_type_is_reported_not_crashed(sess, raw):
    k = raw.key("stream:one")
    raw.client.xadd(k, {b"f": b"\xff"})
    head = sess.open_value(k).result(TIMEOUT)
    assert head.type == "stream" and head.size == 1


# ---------------------------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------------------------
def test_scan_returns_exact_binary_key_names_types_and_ttls(sess, raw, prefix):
    names = [b"a\x00b", b"\xff\xfe", PERSIAN, b"new\nline", "é".encode(), "é".encode(), b"<b>"]
    keys = {}
    for i, n in enumerate(names):
        k = raw.key(b"scan:" + n)
        raw.client.set(k, b"v")
        keys[k] = "string"
    hk = raw.key("scan:hash")
    raw.client.hset(hk, "f", "v")
    keys[hk] = "hash"
    ek = raw.key("scan:ttl")
    raw.client.set(ek, b"v", ex=500)
    keys[ek] = "string"
    # SCAN MATCH is a glob: the binary name bytes could be misread, so match the prefix only
    pattern = prefix.decode() + "*:scan:*"
    got: dict[bytes, tuple[str, int]] = {}
    cursor = 0
    for _ in range(200):
        page = sess.scan_page(cursor, pattern, 1000).result(TIMEOUT)
        for k, t, ttl in zip(page.keys, page.types, page.ttls):
            got[k] = (t, ttl)
        cursor = page.cursor
        if cursor == 0:
            break
    assert cursor == 0
    # identical bytes, none lost; extras can only be this module's own keys from the other RESP run
    assert set(keys) <= set(got) and set(got) - set(keys) <= set(raw.owned_keys)
    assert {k: got[k][0] for k in keys} == keys
    assert 490 <= got[ek][1] <= 500 and got[hk][1] == -1


# ---------------------------------------------------------------------------------------------
# the same bytes through the value-panel presenter (copy paths carry bytes, not decoded text)
# ---------------------------------------------------------------------------------------------
class Panel:
    def __init__(self): self.calls = []

    def __getattr__(self, n):
        def f(*a): self.calls.append((n, a))
        return f

    def last(self, name):
        hits = [a for c, a in self.calls if c == name]
        return hits[-1] if hits else None


def immediate(fut, cb):
    fut.add_done_callback(lambda f: cb(f.exception() or f.result()))


def test_presenter_copy_hex_equals_stored_bytes_for_5mib(sess, raw):
    data = random.Random(99).randbytes(5 * 1024 * 1024)
    k = raw.key("pres:5mib")
    raw.client.set(k, data)
    v = Panel()
    p = ValuePanelPresenter(v, sess, immediate)
    p.open(k)
    wait_for(lambda: v.last("show_text") is not None, what="first chunk shown")
    p.on_load_more()                                             # second chunk (the remaining 1 MiB)
    want = data.hex(" ")

    def all_loaded() -> bool:                                    # copy works on the loaded part: poll until complete
        p.on_copy("hex")
        return len(v.last("set_clipboard")[0]) == len(want)
    wait_for(all_loaded, what="all chunks loaded")
    assert v.last("set_clipboard")[0] == want


@pytest.mark.parametrize("name", ["all_bytes", "invalid_utf8", "persian", "nul_inside", "bidi_zw"])
def test_presenter_copy_paths_are_faithful(sess, raw, name):
    data = STRINGS[name]
    k = raw.key(f"pres:{name}")
    raw.client.set(k, data)
    v = Panel()
    p = ValuePanelPresenter(v, sess, immediate)
    p.open(k)
    wait_for(lambda: v.last("show_text") is not None, what="value shown")
    p.on_copy("hex")
    assert bytes.fromhex(v.last("set_clipboard")[0]) == data
    p.on_copy("raw")
    clip = v.last("set_clipboard")[0]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        assert clip == escape_bytes(data)                         # undecodable: visible escapes, never U+FFFD
    else:
        assert clip == text and clip.encode("utf-8") == data      # valid UTF-8 is copied verbatim


def test_presenter_hash_table_shows_every_field_once(sess, raw):
    k = raw.key("pres:hash")
    exp = {b"f%d" % i: b"v%d\xff" % i for i in range(30)}
    raw.client.hset(k, mapping=exp)
    v = Panel()
    p = ValuePanelPresenter(v, sess, immediate)
    p.open(k)
    wait_for(lambda: v.last("show_table") is not None, what="table shown")
    rows = v.last("show_table")[1]
    assert sorted(rows) == sorted([f.decode(), val.decode("utf-8", "backslashreplace")] for f, val in exp.items())


# ---------------------------------------------------------------------------------------------
# the read gate
# ---------------------------------------------------------------------------------------------
GATED = [
    ("SET", lambda k: ("SET", k, b"changed")),
    ("set lower", lambda k: ("set", k, b"changed")),
    ("APPEND", lambda k: ("APPEND", k, b"x")),
    ("DEL", lambda k: ("DEL", k)),
    ("UNLINK", lambda k: ("UNLINK", k)),
    ("EXPIRE", lambda k: ("EXPIRE", k, 1)),
    ("PERSIST", lambda k: ("PERSIST", k)),
    ("RENAME", lambda k: ("RENAME", k, k + b":renamed")),
    ("GETSET", lambda k: ("GETSET", k, b"x")),
    ("SETRANGE", lambda k: ("SETRANGE", k, 0, b"zz")),
    ("INCR", lambda k: ("INCR", k)),
    ("HSET", lambda k: ("HSET", k, b"f", b"v")),
    ("LPUSH", lambda k: ("LPUSH", k, b"x")),
    ("GET", lambda k: ("GET", k)),                    # even a harmless read is not on the allow-list
]


@pytest.mark.parametrize("label,mk", GATED, ids=[g[0] for g in GATED])
def test_write_through_session_is_refused_and_key_unchanged(sess, raw, label, mk):
    k = raw.key("gate:victim")
    raw.client.set(k, b"original", ex=3000)
    before_dump = raw.client.dump(k)
    seq = sess.log.seq
    with pytest.raises(CommandNotAllowed):
        sess._submit(lambda: sess._exec(*mk(k))).result(TIMEOUT)
    assert raw.client.get(k) == b"original"
    assert raw.client.dump(k) == before_dump
    assert 2990 <= raw.client.ttl(k) <= 3000
    assert not raw.client.exists(k + b":renamed")
    blocked = [e for e in sess.log.snapshot(seq) if getattr(e, "status", "") == "blocked"]
    assert blocked, "a refused command must be logged as blocked (and never sent)"
    # the session is still healthy after a refusal (a gate refusal is not a connection loss)
    assert sess.status.state.value == "connected"
    assert int(sess.dbsize().result(TIMEOUT)) >= 1


def test_gate_refuses_pipelined_writes_too(sess, raw):
    k = raw.key("gate:pipe")
    raw.client.set(k, b"original")
    with pytest.raises(CommandNotAllowed):
        sess._submit(lambda: (sess._gate("TYPE", k), sess._gate("SET", k, b"x"))).result(TIMEOUT)
    assert raw.client.get(k) == b"original"


def test_session_reads_never_modify_any_of_our_keys(sess, raw, prefix):
    """Snapshot every key this module owns, run all read paths, compare dumps and TTL buckets."""
    k1, k2, k3, k4 = (raw.key(f"nomod:{t}") for t in ("s", "h", "l", "z"))
    raw.client.set(k1, b"\xff" * 10)
    raw.client.hset(k2, mapping={b"a": b"1", b"b": b"2"})
    raw.client.rpush(k3, b"x", b"y")
    raw.client.zadd(k4, {b"m": 1.5})
    snap = {k: raw.client.dump(k) for k in (k1, k2, k3, k4)}
    for k, t in ((k1, "string"), (k2, "hash"), (k3, "list"), (k4, "zset")):
        sess.open_value(k).result(TIMEOUT)
        sess.read_value(k, t, -1).result(TIMEOUT)
        if t != "string":
            read_all_rows(sess, k, t)
    assert {k: raw.client.dump(k) for k in snap} == snap
