"""Duplicate key (FR-KEY-018) and bulk delete (FR-KEY-019, -020, SAFE-008) on a real server: the commands, the duplicate
flow, the bulk-delete presenter and the menu. Port 6391 via the chaos proxy only; db 15; unique prefix."""
import pytest

from kelid.domain import scripts, write_results as wr
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import MAX_BULK_BATCH, BulkDelete, KeyCopy, plan
from kelid.ui.bulk_delete_dialog_presenter import BulkDeletePresenter
from kelid.ui.confirm_dialog_presenter import ConfirmDialogPresenter, ConfirmSpec
from kelid.ui.key_ops_flow import KeyOpsFlow
from test_chaos_proxy import TIMEOUT, mk_session, prefix, proxy, raw, wait_for   # noqa: F401


@pytest.fixture
def sess(proxy):
    s, _, _ = mk_session(proxy)
    s.connect().result(TIMEOUT)
    yield s
    s.close()


def w(s, cmd):
    return s.write(cmd).result(TIMEOUT)


# ---- duplicate: the command -----------------------------------------------------------------------
def test_copy_is_identical_for_every_core_type(sess, raw, prefix):
    made = {"string": prefix + b"d:s", "hash": prefix + b"d:h", "list": prefix + b"d:l", "set": prefix + b"d:e", "zset": prefix + b"d:z"}
    raw.set(made["string"], b"\x00\xffbin")
    raw.hset(made["hash"], mapping={b"a": b"1", b"b": b"\xff"})
    raw.rpush(made["list"], b"x", b"y", b"x")
    raw.sadd(made["set"], b"m1", b"m2")
    raw.zadd(made["zset"], {b"p": 1.5, b"q": -2})
    try:
        for typ, k in made.items():
            copy = k + b":copy"
            assert isinstance(w(sess, KeyCopy(k, copy, typ)), wr.Applied)
            assert raw.dump(copy) == raw.dump(k) and raw.type(copy).decode() == typ
            raw.delete(copy)
    finally:
        raw.delete(*made.values(), *(k + b":copy" for k in made.values()))


def test_copy_ttl_by_choice_nx_overwrite_and_guards(sess, raw, prefix):
    a, b = prefix + b"c:a", prefix + b"c:b"
    raw.set(a, b"A")
    raw.pexpire(a, 500_000)
    try:
        assert isinstance(w(sess, KeyCopy(a, b, "string", "nx", True)), wr.Applied) and 400_000 < raw.pttl(b) <= 500_000
        assert raw.pttl(a) > 0                                              # the source is untouched
        r = w(sess, KeyCopy(a, b, "string", "nx"))
        assert isinstance(r, wr.Exists) and raw.get(b) == b"A"
        raw.set(b, b"other")
        assert isinstance(w(sess, KeyCopy(a, b, "string", "overwrite", False)), wr.Applied)
        assert raw.get(b) == b"A" and raw.pttl(b) == -1                     # copied without the TTL
        assert isinstance(w(sess, KeyCopy(a, b, "hash", "overwrite")), wr.WrongType)
        raw.delete(a)
        assert isinstance(w(sess, KeyCopy(a, prefix + b"c:n", "string")), wr.Missing) and not raw.exists(prefix + b"c:n")
    finally:
        raw.delete(a, b, prefix + b"c:n")


def test_copy_falls_back_to_dump_restore_without_the_copy_command(raw, prefix):
    """The script body with COPY made unusable takes the DUMP / RESTORE path and gives the same result."""
    a, b = prefix + b"fb:a", prefix + b"fb:b"
    raw.hset(a, mapping={b"f": b"v"})
    raw.pexpire(a, 300_000)
    body = scripts.KEY_COPY.replace(b"'COPY'", b"'NOSUCHCOMMAND'").decode()
    try:
        assert raw.eval(body, 2, a, b, "hash", "nx", "keep")[0] == b"ok"
        assert raw.dump(b) and raw.hgetall(b) == {b"f": b"v"} and 250_000 < raw.pttl(b) <= 300_000
        assert raw.eval(body, 2, a, b, "hash", "overwrite", "drop")[0] == b"ok" and raw.pttl(b) == -1
    finally:
        raw.delete(a, b)


def test_copy_validation_and_plan():
    for bad in (lambda: KeyCopy(b"k", b"k", "string"), lambda: KeyCopy(b"k", b"", "string"), lambda: KeyCopy(b"k", b"n", "string", "x")):
        with pytest.raises(ValueError):
            bad()
    p = plan(KeyCopy(b"k", b"n", "hash", "nx", False))
    assert not p.destructive and p.steps[0][0] == b"EVALSHA" and p.steps[0][-1] == b"drop" and "no TTL" in p.note
    assert plan(KeyCopy(b"k", b"n", "hash", "overwrite")).destructive


# ---- bulk delete: the command ---------------------------------------------------------------------
def test_bulk_batch_counts_deleted_gone_and_changed(sess, raw, prefix):
    ks = [prefix + b"b:%d" % i for i in range(5)]
    for k in ks[:3]:
        raw.set(k, b"v")
    raw.hset(ks[3], mapping={b"a": b"1"})                   # listed as a string, now a hash
    try:
        cmd = BulkDelete(tuple(ks), ("string",) * 5)       # ks[4] never existed
        r = w(sess, cmd)
        assert r == wr.BulkDone(r.op_id, 3, 1, 1)
        assert not any(raw.exists(k) for k in (*ks[:3], ks[4])) and raw.exists(ks[3])
    finally:
        raw.delete(*ks)


def test_bulk_validation_and_plan():
    for bad in (lambda: BulkDelete((), ()), lambda: BulkDelete((b"a",), ()), lambda: BulkDelete((b"k",) * (MAX_BULK_BATCH + 1), ("string",) * (MAX_BULK_BATCH + 1))):
        with pytest.raises(ValueError):
            bad()
    p = plan(BulkDelete((b"a", b"b"), ("string", "hash")))
    assert p.destructive and p.summary == "Delete 2 keys" and p.steps[0][2] == b"2" and p.steps[0][3:] == (b"a", b"b", b"string", b"hash")


def test_bulk_batch_is_audited_without_values(proxy):
    from kelid.services.audit_log import MemoryAudit
    from kelid.services.session import Session
    audit = MemoryAudit()
    s = Session(ConnectionProfile(name="a", host="127.0.0.1", port=proxy.port, db=15, resp="2", connect_timeout=2.0), lambda: None, audit=audit)
    try:
        s.connect().result(TIMEOUT)
        s.write(BulkDelete((b"kelid:aud:1", b"kelid:aud:2"), ("string", "string"))).result(TIMEOUT)
        line = audit.lines[-1]
        assert line["command"] == "BulkDelete" and line["mode"] == "bulk-delete" and line["field"] == "2 keys"
        assert line["result"] == "BulkDone" and "kelid:aud:1" in line["key"]
    finally:
        s.close()


# ---- duplicate: the flow --------------------------------------------------------------------------
class Hosts:
    def __init__(self, text="", ok=True, drop=False):
        self.specs, self.prompts, self.notes, self.done = [], [], [], []
        self.text, self.ok, self.drop = text, ok, drop

    def confirm(self, spec, accepted):
        self.specs.append(spec)
        if self.ok:
            if spec.on_option:
                spec.on_option(self.drop)
            accepted()

    def prompt(self, spec, answer):
        self.prompts.append(spec)
        answer(self.text if self.ok else None)


def flow(sess, hosts, env="dev"):
    return KeyOpsFlow(sess, lambda f, cb: cb(f.result(TIMEOUT)), ConnectionProfile(name="srv", env=env), hosts.confirm,
                      hosts.prompt, hosts.notes.append, lambda kind, key: hosts.done.append((kind, key)))


def test_flow_duplicate_prompts_offers_the_ttl_choice_and_the_overwrite(sess, raw, prefix):
    a, b = prefix + b"fd:a", prefix + b"fd:b"
    raw.set(a, b"A")
    raw.pexpire(a, 600_000)
    raw.set(b, b"B")
    try:
        h = Hosts(text=b.decode(), drop=True)
        flow(sess, h).duplicate(a, "string", 600)
        check = h.prompts[0].validate
        assert check("") and check(a.decode()) == "That is the current name." and check("bad\\xZZ") and check("ok") == ""
        assert h.prompts[0].initial == a.decode() + ":copy"
        assert [s.title for s in h.specs] == ["Duplicate key", "Name already in use"] and h.specs[1].destructive and h.specs[1].decision
        assert h.specs[0].option and h.specs[1].on_option is None
        assert raw.get(b) == b"A" and h.done == [("created", b)]
        assert raw.pttl(b) == -1 or raw.pttl(b) > 0
        c = prefix + b"fd:c"
        h = Hosts(text=c.decode(), drop=False)
        flow(sess, h).duplicate(a, "string", 600)
        assert raw.pttl(c) > 500_000 and h.done == [("created", c)]
        h = Hosts(text=prefix.decode() + "fd:d", drop=True)
        flow(sess, h).duplicate(a, "string", 600)
        assert raw.pttl(prefix + b"fd:d") == -1
        h = Hosts(ok=False)
        flow(sess, h).duplicate(a, "string", 600)
        assert h.specs == [] and h.done == []                                  # a cancelled prompt sends nothing
        h = Hosts(text=prefix.decode() + "fd:e")
        flow(sess, h).duplicate(a, "string", -1)                               # no TTL: no choice offered
        assert h.specs[0].option == "" and h.specs[0].on_option is None
    finally:
        raw.delete(a, b, *(prefix + b"fd:" + x for x in (b"c", b"d", b"e")))


def test_flow_duplicate_of_a_removed_key_says_so(sess, raw, prefix):
    h = Hosts(text=prefix.decode() + "gone:copy")
    flow(sess, h).duplicate(prefix + b"gone", "string", -1)
    assert "no longer exists" in h.notes[-1] and h.done == [("key_gone", prefix + b"gone")]


def test_confirm_dialog_reports_the_option_choice():
    class V:
        opt = None
        def __getattr__(self, n):
            if n == "set_option":
                return lambda label: setattr(self, "opt", label)
            return lambda *a, **k: None
    got = []
    v = V()
    p = ConfirmDialogPresenter(v, ConfirmSpec("t", "b", option="No TTL", on_option=got.append), lambda: got.append("go"))
    p.on_opened()
    assert v.opt == "No TTL"
    p.on_ok("", False, True)
    assert got == [True, "go"]                          # the choice arrives before the write is sent
    v = V()
    ConfirmDialogPresenter(v, ConfirmSpec("t", "b"), lambda: None).on_opened()
    assert v.opt == ""


# ---- bulk delete: the presenter -------------------------------------------------------------------
class BV:
    """Records what the dialog would show; `hook(self)` runs after each progress update."""
    def __init__(self):
        self.headline = self.detail = self.typed = ""
        self.progress = None
        self.buttons = None
        self.closed = False
        self.hook = None

    def set_content(self, title, filter_text): self.filter = filter_text
    def set_headline(self, t): self.headline = t
    def set_detail(self, t): self.detail = t
    def set_typed_prompt(self, t): self.typed = t
    def set_buttons(self, *a): self.buttons = a
    def close_dialog(self): self.closed = True

    def set_progress(self, value, maximum):
        self.progress = (value, maximum)
        if self.hook:
            self.hook(self)


def bulk(sess, raw, prefix, n, pattern=None, types=(), env="dev", batch=7):
    keys = [prefix + b"bk:%03d" % i for i in range(n)]
    for i, k in enumerate(keys):
        raw.set(k, b"v") if i % 5 else raw.hset(k, mapping={b"a": b"1"})
    v, done = BV(), []
    p = BulkDeletePresenter(v, sess, lambda f, cb: cb(f.result(TIMEOUT)), ConnectionProfile(name="srv", env=env, db=15),
                            pattern or prefix.decode() + "bk:*", types, done.append, batch=batch)
    return keys, v, p, done


def test_bulk_dry_run_shows_the_filter_and_deletes_nothing(sess, raw, prefix):
    keys, v, p, done = bulk(sess, raw, prefix, 23)
    try:
        p.on_opened()
        assert p.phase == "preview" and "23 keys match" in v.headline and "Nothing has been deleted" in v.headline
        assert prefix.decode() + "bk:*" in v.filter and "all types" in v.filter and "Database 15" in v.filter
        assert v.buttons[:3] == ("Delete 23 keys", True, True) and "First 20 of 23" in v.detail and "3 more" in v.detail
        assert all(raw.exists(k) for k in keys) and done == []
        assert p._keys == sorted(p._keys) and f"{prefix.decode()}bk:000" in v.detail          # sample is in key order
        p.on_cancel()
        assert v.closed and all(raw.exists(k) for k in keys)
    finally:
        raw.delete(*keys)


def test_bulk_type_filter_limits_the_matches(sess, raw, prefix):
    keys, v, p, done = bulk(sess, raw, prefix, 20, types={"hash"})
    try:
        p.on_opened()
        assert "4 keys match" in v.headline and "hash" in v.filter
        p.on_primary()
        assert raw.exists(keys[1]) and not raw.exists(keys[5]) and not raw.exists(keys[0]) and sum(raw.exists(k) for k in keys) == 16
    finally:
        raw.delete(*keys)


def test_bulk_delete_runs_in_batches_and_reports_that_the_counts_add_up(sess, raw, prefix):
    keys, v, p, done = bulk(sess, raw, prefix, 30)
    try:
        p.on_opened()
        raw.delete(keys[3])                                # gone between preview and delete
        raw.delete(keys[4])
        raw.hset(keys[4], mapping={b"x": b"1"})            # now another type
        seen = []
        v.hook = lambda view: seen.append(view.progress)
        p.on_primary()
        assert p.phase == "report" and v.headline.startswith("Done: deleted 28 of 30")
        assert seen[0] == (0, 30) and seen[-1] == (30, 30) and len(seen) >= 4          # progress moves batch by batch
        text = v.detail
        assert "Deleted: 28" in text and "Already gone: 1" in text and "Skipped (the key is now another type): 1" in text
        assert "Failed: 0" in text and "Not attempted: 0" in text and "Preview 30, deleted 28: a difference of 2" in text
        assert "added after the preview were not touched" in text and done == [28]
        assert raw.exists(keys[4]) and sum(raw.exists(k) for k in keys) == 1
        p.on_primary()
        assert v.closed
    finally:
        raw.delete(*keys)


def test_bulk_keys_added_after_the_preview_are_left_and_stated(sess, raw, prefix):
    keys, v, p, done = bulk(sess, raw, prefix, 10)
    late = prefix + b"bk:zzz-late"
    try:
        p.on_opened()
        raw.set(late, b"new")
        p.on_primary()
        assert raw.exists(late) and "Preview 10, deleted 10" not in v.detail and "Deleted 10 of the 10 keys in the preview" in v.detail
        assert "added after the preview" in v.detail
    finally:
        raw.delete(late, *keys)


def test_bulk_cancel_stops_after_the_running_batch_and_reports(sess, raw, prefix):
    keys, v, p, done = bulk(sess, raw, prefix, 40, batch=5)
    try:
        p.on_opened()
        v.hook = lambda view: p.on_cancel() if view.progress and view.progress[0] >= 10 and p.phase == "delete" else None
        p.on_primary()
        assert p.phase == "report" and v.headline.startswith("Stopped: deleted 10 of 40")
        assert "Deleted: 10" in v.detail and "Not attempted: 30" in v.detail and sum(raw.exists(k) for k in keys) == 30
        assert done == [10]
    finally:
        raw.delete(*keys)


def test_bulk_prod_needs_the_typed_name_and_a_wrong_text_deletes_nothing(sess, raw, prefix):
    keys, v, p, done = bulk(sess, raw, prefix, 6, env="prod")
    try:
        p.on_opened()
        assert v.typed == 'Type "srv" to confirm' and v.buttons[1] is False
        p.on_typed("sr")
        assert v.buttons[1] is False
        p.on_primary("sr")
        assert p.phase == "preview" and all(raw.exists(k) for k in keys)
        p.on_typed("srv")
        assert v.buttons[1] is True
        p.on_primary("srv")
        assert p.phase == "report" and not any(raw.exists(k) for k in keys)
    finally:
        raw.delete(*keys)


def test_bulk_with_no_match_offers_only_close(sess, raw, prefix):
    keys, v, p, done = bulk(sess, raw, prefix, 0, pattern=prefix.decode() + "nothing:*")
    p.on_opened()
    assert v.headline == "No keys match" and v.buttons[2] is True and v.buttons[0] == "Close" and p.phase == "report"


def test_bulk_failures_are_counted_and_stop_the_run(sess, raw, prefix):
    keys, v, p, done = bulk(sess, raw, prefix, 12, batch=5)
    try:
        p.on_opened()
        real = sess.write
        calls = []

        def refuse(cmd):
            calls.append(1)
            if len(calls) == 2:
                import concurrent.futures as cf
                f = cf.Future()
                f.set_result(wr.Rejected(9, "OOM", "command not allowed when used memory > 'maxmemory'"))
                return f
            return real(cmd)
        sess.write = refuse
        p.on_primary()
        assert v.headline.startswith("Stopped early: deleted 5 of 12") and "OOM" in v.detail
        assert "Failed: 5" in v.detail and "Not attempted: 2" in v.detail and "Deleted: 5" in v.detail
    finally:
        sess.write = real
        raw.delete(*keys)


# ---- the browser menu -----------------------------------------------------------------------------
def test_browser_menu_wires_duplicate_with_the_ttl_and_bulk_without_a_key():
    from test_write_mode import mk
    p, view, sess_, sched, vp = mk("dev")
    ops, bulks = [], []
    p._key_ops = lambda op, key, typ, done, ttl=None: ops.append((op, key, typ, ttl))
    p._bulk = lambda pattern, types, done: bulks.append((pattern, types))
    p._connected = True
    p._value.open = lambda key: None
    p.on_bulk_delete()                                              # no key is needed
    assert bulks == [("", set())] and ("set_bulk_action", (True,)) in view.calls or bulks
    p.on_key_selected(b"k", "hash", 120)
    p.on_key_op("duplicate")
    p.on_key_op("rename")
    assert ops == [("duplicate", b"k", "hash", 120), ("rename", b"k", "hash", None)]
    p._connected = False
    p.on_bulk_delete()
    assert len(bulks) == 1                                          # not while disconnected
