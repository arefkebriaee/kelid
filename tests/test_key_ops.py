"""R2-A rest: delete, rename and TTL edit on a real server (FR-KEY-015 to -017), the TTL parser, the flow with
fake hosts, the prompt dialog and the Key actions menu. Port 6391 via the chaos proxy only; db 15; unique prefix."""
import time

import pytest
from PySide6.QtWidgets import QApplication

from kelid.domain import write_results as wr
from kelid.domain.key_ops import parse_ttl
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import KeyDelete, KeyRename, KeyTtl, plan
from kelid.ui import theme
from kelid.ui.key_ops_flow import KeyOpsFlow
from kelid.ui.prompt_dialog_presenter import PromptDialogPresenter, PromptSpec
from kelid.ui.prompt_dialog_view import PromptDialogView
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


# ---- the commands ------------------------------------------------------------------------------------
def test_delete_removes_the_key_only_if_the_type_is_unchanged(sess, raw, prefix):
    k = prefix + b"k:del"
    raw.hset(k, mapping={b"a": b"1"})
    try:
        r = w(sess, KeyDelete(k, "string"))
        assert isinstance(r, wr.WrongType) and r.actual == "hash" and raw.exists(k)
        assert isinstance(w(sess, KeyDelete(k, "hash")), wr.Applied) and not raw.exists(k)
        assert isinstance(w(sess, KeyDelete(k, "hash")), wr.Missing)
    finally:
        raw.delete(k)


def test_rename_keeps_ttl_refuses_a_taken_name_and_can_overwrite(sess, raw, prefix):
    a, b = prefix + b"k:a\x00", prefix + b"k:b"
    raw.rpush(a, b"x", b"y")
    raw.pexpire(a, 400_000)
    raw.set(b, b"other")
    try:
        r = w(sess, KeyRename(a, b, "list", "nx"))
        assert isinstance(r, wr.Exists) and raw.get(b) == b"other" and raw.exists(a)
        assert isinstance(w(sess, KeyRename(a, b, "list", "overwrite")), wr.Applied)
        assert raw.lrange(b, 0, -1) == [b"x", b"y"] and not raw.exists(a) and raw.pttl(b) > 300_000
        c = prefix + b"k:c"
        assert isinstance(w(sess, KeyRename(b, c, "list", "nx")), wr.Applied) and raw.exists(c)
        assert isinstance(w(sess, KeyRename(b, c, "list", "nx")), wr.Missing)
        raw.set(b, b"s")
        assert isinstance(w(sess, KeyRename(b, c, "list", "overwrite")), wr.WrongType) and raw.exists(c)
    finally:
        raw.delete(a, b, prefix + b"k:c")


def test_ttl_set_relative_absolute_and_persist(sess, raw, prefix):
    k = prefix + b"k:ttl"
    raw.set(k, b"v")
    try:
        assert isinstance(w(sess, KeyTtl(k, "string", "in", 90_000)), wr.Applied) and 80_000 < raw.pttl(k) <= 90_000
        at = int(time.time() * 1000) + 120_000
        assert isinstance(w(sess, KeyTtl(k, "string", "at", at)), wr.Applied) and 110_000 < raw.pttl(k) <= 120_000
        assert isinstance(w(sess, KeyTtl(k, "string", "persist")), wr.Applied) and raw.pttl(k) == -1
        assert isinstance(w(sess, KeyTtl(k, "hash", "in", 5000)), wr.WrongType) and raw.pttl(k) == -1
        raw.delete(k)
        assert isinstance(w(sess, KeyTtl(k, "string", "in", 5000)), wr.Missing)
    finally:
        raw.delete(k)


def test_validation_and_plans():
    for bad in (lambda: KeyRename(b"k", b"k", "string"), lambda: KeyRename(b"k", b"", "string"),
                lambda: KeyRename(b"k", b"n", "string", "x"), lambda: KeyTtl(b"k", "string", "in", 0),
                lambda: KeyTtl(b"k", "string", "soon", 5), lambda: KeyDelete("k", "string")):
        with pytest.raises((ValueError, TypeError)):
            bad()
    for cmd, destructive in [(KeyDelete(b"k", "string"), True), (KeyRename(b"k", b"n", "string"), False),
                             (KeyRename(b"k", b"n", "string", "overwrite"), True), (KeyTtl(b"k", "string", "persist"), False),
                             (KeyTtl(b"k", "string", "in", 5), False)]:
        p = plan(cmd)
        assert len(p.steps) == 1 and p.steps[0][0] == b"EVALSHA" and p.destructive is destructive and p.note
    assert plan(KeyRename(b"k", b"n", "string")).steps[0][2] == b"2"


@pytest.mark.parametrize("cmdf,setup,expect", [
    (lambda k, n: KeyDelete(k, "string"), None, "matches_new"),
    (lambda k, n: KeyDelete(k, "string"), "string", "matches_old"),
    (lambda k, n: KeyDelete(k, "string"), "hash", "different"),
    (lambda k, n: KeyRename(k, n, "string"), ("dst", "string"), "matches_new"),
    (lambda k, n: KeyRename(k, n, "string"), ("src", "string"), "matches_old"),
    (lambda k, n: KeyRename(k, n, "string"), None, "different"),
    (lambda k, n: KeyTtl(k, "string", "persist"), "string", "matches_new"),
    (lambda k, n: KeyTtl(k, "string", "persist"), ("ttl", 50_000), "matches_old"),
    (lambda k, n: KeyTtl(k, "string", "in", 60_000), ("ttl", 59_000), "matches_new"),
    (lambda k, n: KeyTtl(k, "string", "in", 60_000), "string", "different"),
    (lambda k, n: KeyTtl(k, "string", "at", int(time.time() * 1000) + 60_000), ("ttl", 59_000), "matches_new"),
    (lambda k, n: KeyTtl(k, "string", "in", 60_000), None, "different"),
])
def test_verify_after_an_unknown_outcome(sess, raw, prefix, proxy, cmdf, setup, expect):
    k, n = prefix + b"v:src", prefix + b"v:dst"
    raw.delete(k, n)
    if setup:
        if isinstance(setup, tuple) and setup[0] == "dst":
            raw.set(n, b"v")
        elif isinstance(setup, tuple) and setup[0] == "ttl":
            raw.set(k, b"v", px=setup[1])
        elif setup == "hash":
            raw.hset(k, b"f", b"v")
        else:
            raw.set(k, b"v")
    try:
        sess.ledger.mark_unknown(9, cmdf(k, n))
        m = proxy.mark()
        assert sess.verify(9).result(TIMEOUT) == expect
        assert not ({b"UNLINK", b"RENAME", b"PEXPIRE", b"PERSIST", b"EVALSHA", b"EVAL", b"DEL"} & set(proxy.names(m)))
    finally:
        raw.delete(k, n)


def test_lost_reply_never_replays_a_rename(sess, raw, prefix, proxy):
    a, b = prefix + b"k:l1", prefix + b"k:l2"
    raw.set(a, b"v")
    try:
        w(sess, KeyTtl(a, "string", "persist"))                                 # warm the script cache
        m = proxy.mark()
        proxy.arm(lambda c: c[0].upper() == b"EVALSHA" and c[3] == a, "drop")
        assert isinstance(w(sess, KeyRename(a, b, "string")), wr.OutcomeUnknown)
        wait_for(lambda: raw.exists(b), what="server applied")
        assert proxy.names(m).count(b"EVALSHA") == 1 and b"EVAL" not in proxy.names(m)
    finally:
        raw.delete(a, b)


# ---- the TTL text ------------------------------------------------------------------------------------
NOW = 1_800_000_000_000        # 2027-01-15 08:00:00 UTC


@pytest.mark.parametrize("text,how,ms", [
    ("90", "in", 90_000), ("1.5", "in", 1500), ("1500ms", "in", 1500), (" 15M ", "in", 900_000), ("2h", "in", 7_200_000),
    ("7d", "in", 604_800_000), ("none", "persist", 0), ("Persist", "persist", 0),
    ("2027-02-01", "at", 1_801_440_000_000), ("2027-02-01 18:30", "at", 1_801_506_600_000),
    ("2027-02-01T18:30:15", "at", 1_801_506_615_000),
])
def test_parse_ttl_accepts(text, how, ms):
    r = parse_ttl(text, NOW)
    assert not isinstance(r, str) and (r.how, r.ms) == (how, ms) and r.summary


@pytest.mark.parametrize("text", ["", "  ", "0", "-5", "abc", "5x", "1e3", "2027-13-01", "2027-02-30", "2026-01-01",
                                  "2027-01-15 08:00", "99999d", "٣٠"])
def test_parse_ttl_rejects(text):
    r = parse_ttl(text, NOW)
    assert isinstance(r, str) and r


# ---- the flow ----------------------------------------------------------------------------------------
class Hosts:
    def __init__(self, text="", ok=True):
        self.specs, self.prompts, self.notes, self.done = [], [], [], []
        self.text, self.ok = text, ok

    def confirm(self, spec, accepted):
        self.specs.append(spec)
        if self.ok:
            accepted()

    def prompt(self, spec, answer):
        self.prompts.append(spec)
        answer(self.text if self.ok else None)


def flow(sess, hosts, env="dev"):
    return KeyOpsFlow(sess, lambda f, cb: cb(f.result(TIMEOUT)), ConnectionProfile(name="srv", env=env), hosts.confirm,
                      hosts.prompt, hosts.notes.append, lambda kind, key: hosts.done.append((kind, key)))


def test_flow_delete_asks_first_and_prod_needs_the_typed_name(sess, raw, prefix):
    k = prefix + b"f:del"
    raw.set(k, b"v")
    try:
        h = Hosts(ok=False)
        flow(sess, h, "prod").delete(k, "string")
        assert h.specs[0].expected == "srv" and h.specs[0].destructive and raw.exists(k) and h.done == []
        h = Hosts()
        flow(sess, h).delete(k, "string")
        assert h.specs[0].expected is None and not raw.exists(k) and h.done == [("key_gone", k)]
    finally:
        raw.delete(k)


def test_flow_rename_prompts_validates_and_offers_overwrite(sess, raw, prefix):
    a, b = prefix + b"f:a", prefix + b"f:b"
    raw.set(a, b"A")
    raw.set(b, b"B")
    try:
        h = Hosts(text=b.decode())
        flow(sess, h).rename(a, "string")
        check = h.prompts[0].validate
        assert check("") and check(a.decode()) == "That is the current name." and check("bad\\xZZ") and check("ok") == ""
        # first rename (nx) hit the taken name, then the overwrite confirmation was shown and accepted by Hosts
        assert [s.title for s in h.specs] == ["Rename key", "Name already in use"] and h.specs[1].destructive
        assert raw.get(b) == b"A" and not raw.exists(a) and h.done == [("created", b)]
        h = Hosts(ok=False)
        flow(sess, h).rename(b, "string")
        assert h.specs == [] and raw.exists(b) and h.done == []                  # cancelled prompt sends nothing
    finally:
        raw.delete(a, b)


def test_flow_ttl_prompt_review_and_result(sess, raw, prefix):
    k = prefix + b"f:ttl"
    raw.set(k, b"v")
    try:
        h = Hosts(text="2h")
        flow(sess, h).ttl(k, "string")
        assert "expire in" in h.specs[0].body and 7_100_000 < raw.pttl(k) <= 7_200_000 and h.done == [("saved", k)]
        h = Hosts(text="none")
        flow(sess, h).ttl(k, "string")
        assert raw.pttl(k) == -1 and h.specs[0].ok_label == "Remove expiry"
        raw.delete(k)
        h = Hosts(text="5m")
        flow(sess, h).ttl(k, "string")
        assert "no longer exists" in h.notes[-1] and h.done == [("key_gone", k)]
    finally:
        raw.delete(k)


# ---- the prompt dialog and the menu ------------------------------------------------------------------
@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)
    return a


def test_prompt_dialog_enables_ok_only_for_usable_text(app):
    got = []
    v = PromptDialogView()
    p = PromptDialogPresenter(v, PromptSpec("t", "b", "Name", "x", lambda t: "bad" if t == "bad" else ""), got.append)
    v.set_presenter(p)
    p.on_opened()
    assert v.ok.isEnabled() and v.edit.accessibleName() == "Name"
    v.edit.setText("bad")
    assert not v.ok.isEnabled() and v.problem.text() == "bad"
    p.on_ok("bad")
    assert got == []
    v.edit.setText("fine")
    assert v.ok.isEnabled() and v.problem.text() == ""
    v.ok.click()
    assert got == ["fine"]


def test_browser_key_menu_follows_write_state_and_selection():
    from test_write_mode import FakeSession, mk
    p, view, asked, sess, sched = mk("dev")
    ops = []
    p._key_ops = lambda op, key, typ, done: ops.append((op, key, typ))
    p._connected = True
    p._value.open = lambda key: None
    p.on_key_op("rename")
    assert ops == []                                              # writing is off
    p.on_toggle_write()
    p.on_key_selected(b"k", "hash", -1)
    assert ("set_key_actions", (True, "")) in view.calls
    p.on_key_op("delete")
    p.on_key_op("ttl")
    assert ops == [("delete", b"k", "hash"), ("ttl", b"k", "hash")]
    p.on_folder_selected("dir")
    assert view.calls[-1][0] != "set_key_actions" or view.calls[-1][1][0] is False
    p.on_key_op("rename")
    assert len(ops) == 2
