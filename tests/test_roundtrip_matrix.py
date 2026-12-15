"""R2-H, NFR-REL-001 (write form): read, edit, write, read for every data type with arbitrary binary, Persian / bidi,
emoji and the other values that rewrite or confuse text widgets. Runs for RESP2 and RESP3 against whatever server
answers at KELID_TEST_REDIS (default 127.0.0.1:6391); a release matrix swaps the server binary and repeats this file.

What is compared is what the user would see after the write (Session.read_value, the same read the panel uses) and
the raw server state. Port 6391 via the chaos proxy only; db 15; one unique prefix; only our keys are deleted.
"""
import os

import pytest

from kelid.domain import write_results as wr
from kelid.domain.write_commands import (CreateHash, CreateList, CreateSet, CreateZset, HashDelField, HashSetField,
                                         KeyRename, KeyTtl, ListInsert, ListPush, ListRemove, ListSet, SaveString,
                                         SetAdd, SetRemove, SetString, ZsetAdd, ZsetRemove, ZsetSetScore)
from test_chaos_proxy import TIMEOUT, mk_session, prefix, proxy, raw, wait_for   # noqa: F401

CORPUS = {
    "empty": b"",
    "nul": b"\x00",
    "nul_inside": b"a\x00b",
    "high_bytes": b"\xff\xfe\x80",
    "bad_utf8": b"\xc3\x28\xa0\xa1",
    "all_256": bytes(range(256)),
    "persian": "سلام دنیا".encode(),
    "bidi_mixed": "abc سلام 123 עברית".encode(),
    "bidi_control": "file‮gpj.exe⁦x⁩".encode(),
    "emoji_zwj": "👨‍👩‍👧 🏳️‍🌈".encode(),
    "nfc": "é".encode(),
    "nfd": "é".encode(),
    "arabic_indic": "٠١٢٣٤٥".encode(),
    "crlf": b"a\r\nb\r\n",
    "cr_only": b"a\rb",
    "u2028": "a b c".encode(),
    "nbsp_nel": "a b\u0085c".encode(),
    "lua_tricky": b"]]\n--[[ ' \" \\ %s %d \x00 ]=]",
    "escape_text": rb"\x41\n\\",
    "marker_like": b"\x00kelid-marker\x00" + b"0" * 40,
    "ascii": b"plain",
    "one_mib": os.urandom(1 << 20),
}
NAMES = list(CORPUS)
PAIRS = list(zip(NAMES, NAMES[1:] + NAMES[:1]))              # (value, the next value): every item is both old and new


@pytest.fixture(params=["2", "3"], ids=["resp2", "resp3"])
def sess(request, proxy):
    s, _, _ = mk_session(proxy, resp=request.param)
    s.connect().result(TIMEOUT)
    s.set_write_enabled(True).result(TIMEOUT)
    yield s
    s.close()


def w(s, cmd):
    return s.write(cmd).result(TIMEOUT)


def seen(s, key, typ):
    """What the panel would show for this key right now: (rows as bytes lists), via the production read path."""
    d = s.read_value(key, typ, -1).result(TIMEOUT)
    assert not getattr(d, "missing", False)
    return [[bytes(c) for c in r] for r in d.rows]


def applied(r):
    assert isinstance(r, (wr.Applied, wr.Deleted)), r
    return r


# ---- strings -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("old,new", PAIRS)
def test_string_create_save_and_ttl(sess, raw, prefix, old, new):
    k, a, b = prefix + b"rt:s:" + old.encode(), CORPUS[old], CORPUS[new]
    try:
        applied(w(sess, SetString(k, a, "create", 300_000)))
        assert raw.get(k) == a and seen(sess, k, "string") == [[a]]
        applied(w(sess, SaveString(k, a, b)))
        assert raw.get(k) == b and seen(sess, k, "string") == [[b]] and 200_000 < raw.pttl(k) <= 300_000
    finally:
        raw.delete(k)


# ---- hashes ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("old,new", PAIRS)
def test_hash_create_edit_add_delete(sess, raw, prefix, old, new):
    k, a, b = prefix + b"rt:h:" + old.encode(), CORPUS[old], CORPUS[new]
    field = b"f:" + a[:200] + b"\x00" + old.encode()                      # hostile field names too
    other = (b"keep", b"k")
    try:
        applied(w(sess, CreateHash(k, ((field, a), other), 300_000)))
        assert raw.hgetall(k) == {field: a, b"keep": b"k"}
        applied(w(sess, HashSetField(k, field, a, b)))
        assert raw.hget(k, field) == b and raw.hget(k, b"keep") == b"k" and 200_000 < raw.pttl(k) <= 300_000
        assert sorted(seen(sess, k, "hash")) == sorted([[field, b], [b"keep", b"k"]])
        applied(w(sess, HashSetField(k, b"added:" + new.encode(), None, a)))
        assert raw.hget(k, b"added:" + new.encode()) == a
        r = applied(w(sess, HashDelField(k, field, b)))
        assert r.left == 2 and set(raw.hkeys(k)) == {b"keep", b"added:" + new.encode()}
    finally:
        raw.delete(k)


# ---- lists -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("old,new", PAIRS)
def test_list_create_set_insert_push_remove(sess, raw, prefix, old, new):
    k, a, b = prefix + b"rt:l:" + old.encode(), CORPUS[old], CORPUS[new]
    try:
        applied(w(sess, CreateList(k, (a, b"mid"), 300_000)))
        applied(w(sess, ListSet(k, 0, 2, a, b)))
        assert raw.lrange(k, 0, -1) == [b, b"mid"] and 200_000 < raw.pttl(k) <= 300_000
        applied(w(sess, ListInsert(k, 1, 2, b"mid", a, "after")))
        applied(w(sess, ListPush(k, "head", a, 3)))
        assert raw.lrange(k, 0, -1) == [a, b, b"mid", a]
        assert [r[1] for r in seen(sess, k, "list")] == [a, b, b"mid", a]
        applied(w(sess, ListRemove(k, 3, 4, a)))
        assert raw.lrange(k, 0, -1) == [a, b, b"mid"]
        applied(w(sess, ListRemove(k, 0, 3, a)))
        assert raw.lrange(k, 0, -1) == [b, b"mid"]
    finally:
        raw.delete(k)


# ---- sets --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("old,new", PAIRS)
def test_set_create_add_remove(sess, raw, prefix, old, new):
    k, a, b = prefix + b"rt:e:" + old.encode(), CORPUS[old], CORPUS[new]
    members = {a, b"anchor"}
    try:
        applied(w(sess, CreateSet(k, tuple(sorted(members)), 300_000)))
        assert raw.smembers(k) == members
        if b not in members:
            applied(w(sess, SetAdd(k, b)))
            members.add(b)
        assert raw.smembers(k) == members and 200_000 < raw.pttl(k) <= 300_000
        assert sorted(r[0] for r in seen(sess, k, "set")) == sorted(members)
        applied(w(sess, SetRemove(k, a)))
        assert raw.smembers(k) == members - {a}
    finally:
        raw.delete(k)


# ---- sorted sets -------------------------------------------------------------------------------------
SCORES = [b"0", b"-1.5", b"1e300", b"0.1", b"-inf", b"inf", b"123456789012345", b"1e-300"]


@pytest.mark.parametrize("old,new", PAIRS)
def test_zset_create_add_score_remove(sess, raw, prefix, old, new):
    k, a, b = prefix + b"rt:z:" + old.encode(), CORPUS[old], CORPUS[new]
    i = NAMES.index(old)
    s1, s2 = SCORES[i % len(SCORES)], SCORES[(i + 3) % len(SCORES)]
    try:
        applied(w(sess, CreateZset(k, ((a, s1), (b"anchor", b"5")), 300_000)))
        assert raw.zscore(k, a) == float(s1) and raw.zscore(k, b"anchor") == 5
        applied(w(sess, ZsetSetScore(k, a, s1, s2)))
        assert raw.zscore(k, a) == float(s2) and 200_000 < raw.pttl(k) <= 300_000
        if b != a:
            applied(w(sess, ZsetAdd(k, b, s1)))
            assert raw.zscore(k, b) == float(s1)
        rows = {r[0]: r[1] for r in seen(sess, k, "zset")}
        assert set(rows) == {a, b, b"anchor"} and float(rows[a]) == float(s2)
        applied(w(sess, ZsetRemove(k, a, s2)))
        assert raw.zscore(k, a) is None and raw.zscore(k, b"anchor") == 5
    finally:
        raw.delete(k)


# ---- key operations on hostile names -----------------------------------------------------------------
@pytest.mark.parametrize("name", NAMES)
def test_rename_to_and_from_hostile_names_keeps_value_and_ttl(sess, raw, prefix, name):
    src, dst = prefix + b"rt:n:src", prefix + b"rt:n:" + CORPUS[name][:300]
    raw.set(src, b"v")
    raw.pexpire(src, 300_000)
    try:
        applied(w(sess, KeyRename(src, dst, "string")))
        assert raw.get(dst) == b"v" and not raw.exists(src) and 200_000 < raw.pttl(dst) <= 300_000
        applied(w(sess, KeyRename(dst, src, "string")))
        assert raw.get(src) == b"v"
        applied(w(sess, KeyTtl(src, "string", "persist")))
        assert raw.pttl(src) == -1
    finally:
        raw.delete(src, dst)


# ---- big collections: one edit touches one element ---------------------------------------------------
BIG = 20_000


def test_one_edit_in_a_big_collection_changes_only_that_element(sess, raw, prefix):
    kh, kl, ks, kz = (prefix + b"rt:big:" + t for t in (b"h", b"l", b"s", b"z"))
    try:
        pipe = raw.pipeline(transaction=False)
        pipe.hset(kh, mapping={b"f%d" % i: b"v%d" % i for i in range(BIG)})
        pipe.rpush(kl, *[b"e%d" % i for i in range(BIG)])
        pipe.sadd(ks, *[b"m%d" % i for i in range(BIG)])
        pipe.zadd(kz, {b"m%d" % i: i for i in range(BIG)})
        pipe.execute()
        before = (raw.hgetall(kh), raw.lrange(kl, 0, -1), raw.smembers(ks), raw.zrange(kz, 0, -1, withscores=True))
        applied(w(sess, HashSetField(kh, b"f777", b"v777", "سلام".encode())))
        applied(w(sess, ListSet(kl, 12345, BIG, b"e12345", b"\x00\xff")))
        applied(w(sess, SetRemove(ks, b"m9999")))
        applied(w(sess, ZsetSetScore(kz, b"m4242", b"4242", b"-inf")))
        h, l, s, z = before
        h[b"f777"] = "سلام".encode()
        l[12345] = b"\x00\xff"
        s.discard(b"m9999")
        z = [(m, float("-inf") if m == b"m4242" else sc) for m, sc in z]
        assert raw.hgetall(kh) == h and raw.lrange(kl, 0, -1) == l and raw.smembers(ks) == s
        after = raw.zrange(kz, 0, -1, withscores=True)
        assert sorted(after) == sorted(z)
    finally:
        raw.delete(kh, kl, ks, kz)


# ---- through the real edit dialog: the text widget must never rewrite a byte -------------------------
@pytest.mark.parametrize("name", [n for n in NAMES if n != "one_mib"])
def test_the_real_dialog_appends_one_byte_without_touching_the_rest(sess, raw, prefix, name):
    from PySide6.QtWidgets import QApplication
    from kelid.ui.edit_targets import EditRequest
    from test_hash_live import open_editor
    QApplication.instance() or QApplication([])
    k, a = prefix + b"rt:ui:" + name.encode(), CORPUS[name]
    raw.set(k, a)
    try:
        v, p, done = open_editor(sess, EditRequest("string", k, None, a))
        assert not v.save.isEnabled()                                       # opened unchanged: nothing to save
        v.editor.moveCursor(v.editor.textCursor().MoveOperation.End)
        v.editor.insertPlainText("!")
        assert v.save.isEnabled()
        p.on_save()
        assert raw.get(k) == a + b"!" and done == ["saved"]
    finally:
        raw.delete(k)
