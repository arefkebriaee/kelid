"""Console slice E1: reply rendering, masked history, the console's own connection (isolation, errors, loss), and the
presenter flow (parse, guard, large-read warning, history). Port 6391 via the chaos proxy only; db 15; unique prefix."""
import json
import os
import time

import pytest

from kelid.domain.cli_parser import join_args, split_args
from kelid.domain.command_log import mask_args
from kelid.domain.console_render import MAX_BULK, MAX_LINES, render
from kelid.domain.profile import ConnectionProfile
from kelid.services.audit_log import MemoryAudit
from kelid.services.command_log import CommandLog
from kelid.services.console_session import ConsoleResult, ConsoleSession
from kelid.services.history_store import HistoryStore
from kelid.ui.console_presenter import ConsolePresenter
from test_chaos_proxy import TIMEOUT, prefix, proxy, raw, wait_for   # noqa: F401


# ---- rendering ----------------------------------------------------------------------------------------
def test_render_formats_every_reply_type_like_redis_cli():
    assert render(None).text == "(nil)" and render(5).text == "(integer) 5" and render(b"OK").text == "OK"
    assert render(b"a b").text == '"a b"' and render(b"\x00\xffz\n").text == '"\\x00\\xffz\\n"'
    assert render(True).text == "(true)" and render(False).text == "(false)" and render(1.5).text == "(double) 1.5"
    assert render([]).text == "(empty array)" and render({}).text == "(empty hash)" and render(set()).text == "(empty set)"
    assert render([b"a", [1, None, b"x"], b"c"]).text == '1) "a"\n2) 1) (integer) 1\n   2) (nil)\n   3) "x"\n3) "c"'
    assert render({b"k": b"v", b"n": [1, 2]}).text == '1# "k" => "v"\n2# "n" => \n   1) (integer) 1\n   2) (integer) 2'
    assert render({b"b", b"a"}).text == '1~ "a"\n2~ "b"'
    ten = render([b"x"] * 10).text.splitlines()
    assert ten[0] == ' 1) "x"' and ten[9] == '10) "x"'                      # indexes line up like redis-cli


def test_render_raw_mode_prints_plain_values():
    assert render([b"a b", 3, None, b"l1\nl2"], raw=True).text == "a b\n3\n\nl1\nl2"
    assert render(b"\xff\x01", raw=True).text == "\\xff\\x01" and render({b"k": b"v"}, raw=True).text == "k\nv"
    assert render(b"text", raw=True).text == "text"


def test_render_cuts_a_huge_reply_and_says_how_much():
    big = b"z" * (MAX_BULK + 1000)
    r = render(big)
    assert r.truncated and "1,000 bytes not shown" in r.text and f"{len(big):,} bytes in all" in r.text and r.size == len(big)
    assert len(r.text) < MAX_BULK + 200
    many = render([b"x"] * (MAX_LINES + 50))
    assert many.truncated and many.text.count("\n") <= MAX_LINES + 1 and "more than" in many.text
    assert not render([b"x"] * 3).truncated


# ---- history ---------------------------------------------------------------------------------------------
def test_mask_args_hides_secrets_and_keeps_everything_else():
    assert mask_args([b"AUTH", b"user", b"hunter2"]) == [b"AUTH", b"******", b"******"]
    assert mask_args([b"HELLO", b"3", b"AUTH", b"u", b"pw"]) == [b"HELLO", b"3", b"AUTH", b"******", b"******"]
    assert mask_args([b"CONFIG", b"SET", b"requirepass", b"pw"])[-1] == b"******"
    assert mask_args([b"ACL", b"SETUSER", b"u", b">pw", b"on"]) == [b"ACL", b"SETUSER", b"u", b"******", b"on"]
    assert mask_args([b"MIGRATE", b"h", b"1", b"k", b"0", b"5", b"AUTH", b"pw"])[-1] == b"******"
    long = b"v" * 5000
    assert mask_args([b"SET", b"k", long]) == [b"SET", b"k", long]                           # nothing is cut


def test_history_is_persistent_deduplicated_searchable_and_private(tmp_path):
    path = tmp_path / "h" / "srv.jsonl"
    h = HistoryStore(path, limit=5)
    for line in ("GET a", "GET a", "SET b 1", "AUTH ****** ******", "HGETALL h", "GET z", "GET y"):
        h.add(line)
    assert h.items() == ["SET b 1", "AUTH ****** ******", "HGETALL h", "GET z", "GET y"]
    assert HistoryStore(path, limit=5).items() == h.items()                                    # survives a restart
    assert h.search("get") == ["GET y", "GET z", "HGETALL h"] and h.search("HGET") == ["HGETALL h"] and h.search("nope") == []
    assert oct(os.stat(path).st_mode & 0o777) == "0o600" and "hunter2" not in path.read_text()
    path.write_text(path.read_text() + "not json\n" + json.dumps({"x": 1}) + "\n")
    assert HistoryStore(path, limit=5).items() == h.items()                                    # damaged lines are skipped
    assert HistoryStore(None).items() == [] and HistoryStore(tmp_path / "none.jsonl").items() == []


# ---- the console's own connection ---------------------------------------------------------------------
def mk_console(proxy, resp="2", audit=None, env="dev"):
    prof = ConnectionProfile(name="con", env=env, host="127.0.0.1", port=proxy.port, db=15, resp=resp, connect_timeout=2.0,
                             command_timeout=5.0)
    log = CommandLog()
    return ConsoleSession(prof, lambda: None, log, audit=audit), log


def run(c, line):
    return c.run(split_args(line.encode())).result(TIMEOUT)


def test_console_sends_any_command_and_returns_server_errors_verbatim(proxy, raw, prefix):
    c, log = mk_console(proxy)
    k = (prefix + b"c:k").decode()
    try:
        assert run(c, f"SET {k} v").reply == b"OK"
        r = run(c, f"GET {k}")
        assert r.kind == "reply" and r.reply == b"v" and r.ms > 0
        r = run(c, f"LPUSH {k} x")
        assert r.kind == "error" and r.text.startswith("WRONGTYPE") and "Operation against a key" in r.text
        assert run(c, "NOSUCHCMD").text.startswith("ERR unknown command")
        assert run(c, "EVAL \"return 7\" 0").reply == 7                                         # scripts are allowed here (ADR-0025)
        assert run(c, f"DEL {k}").reply == 1 and not raw.exists(k)
        assert any(e.command == "SET" for e in log.snapshot())                                  # the command log shows it too
    finally:
        raw.delete(k)
        c.close()


def test_console_state_is_isolated_from_the_browser_connection(proxy, raw, prefix):
    c, _ = mk_console(proxy)
    k = (prefix + b"c:iso").decode()
    try:
        assert c.db == 15 and run(c, "SELECT 3").reply == b"OK" and c.db == 3
        assert run(c, f"SET {k} in-db-3").reply == b"OK"
        assert not raw.exists(k)                                                                # the shared browser db is untouched
        assert run(c, "MULTI").reply == b"OK" and run(c, f"SET {k} q").reply == b"QUEUED"
        assert run(c, "DISCARD").reply == b"OK"
        assert run(c, "CLIENT SETNAME kelid-console-test").reply == b"OK"
        assert run(c, f"DEL {k}").reply == 1
        run(c, "SELECT 15")
    finally:
        raw.delete(k)
        c.close()


def test_a_server_error_keeps_the_connection_and_its_state(proxy, raw, prefix):
    c, _ = mk_console(proxy)
    k = (prefix + b"c:keep").decode()
    try:
        assert run(c, "SELECT 3").reply == b"OK"
        assert run(c, f"SET {k} s").reply == b"OK"                                              # in db 3: the key lives there
        for line in (f"LPUSH {k} x", "NOSUCHCMD", "AUTH me hunter2", "SET"):
            r = run(c, line)
            assert r.kind == "error" and r.notice == "", (line, r)
        assert c.db == 3 and run(c, "PING").notice == ""                                        # still the same connection
        assert run(c, "AUTH me hunter2").text.startswith(("WRONGPASS", "ERR AUTH", "ERR"))
    finally:
        run(c, f"DEL {k}")
        run(c, "SELECT 15")
        c.close()


def test_console_renders_resp3_maps_and_survives_a_lost_connection(proxy, raw, prefix):
    c, _ = mk_console(proxy, resp="3")
    h = (prefix + b"c:h").decode()
    try:
        assert run(c, f"HSET {h} f v").reply == 1
        r = run(c, f"HGETALL {h}")
        assert isinstance(r.reply, dict) and render(r.reply).text == '1# "f" => "v"'
        proxy.arm(lambda cmd: cmd[0].upper() == b"PING", "drop")                                # the reply is cut: the outcome is unknown
        r = run(c, "PING")
        assert r.kind == "lost" and "will not be sent again" in r.text
        assert run(c, "PING").reply in (b"PONG", "PONG")                                        # the next command reconnects
        run(c, "SELECT 3")
        proxy.kill_all()                                                                        # idle connection dies: redis-py re-makes it
        r = run(c, "PING")
        assert r.kind == "reply" and "reconnected" in r.notice and c.db == 15
    finally:
        raw.delete(h)
        c.close()


def test_console_audit_masks_secrets_and_never_holds_values(proxy):
    audit = MemoryAudit()
    c, log = mk_console(proxy, audit=audit)
    try:
        run(c, "AUTH hunter2 hunter3")
        run(c, "SET kelid:console:aud secret-value-123")
        dump = json.dumps(audit.lines)
        assert "hunter2" not in dump and "secret-value-123" not in dump and "hunter3" not in dump
        assert audit.lines[0]["mode"] == "console" and audit.lines[0]["field"] == "AUTH" and audit.lines[0]["key"] == "******"
        assert audit.lines[1]["field"] == "SET" and audit.lines[1]["key"] == "kelid:console:aud"
        assert "hunter2" not in repr([e.args for e in log.snapshot()])
    finally:
        run(c, "DEL kelid:console:aud")
        c.close()


def test_console_that_cannot_connect_says_so(proxy):
    prof = ConnectionProfile(name="x", host="127.0.0.1", port=1, db=15, connect_timeout=0.5)
    c = ConsoleSession(prof, lambda: None, CommandLog())
    try:
        r = run(c, "PING")
        assert r.kind == "notsent" and "Could not connect" in r.text
    finally:
        c.close()
    assert c.run([b"PING"]).result(TIMEOUT).kind == "notsent"                                   # closed: nothing is sent


# ---- the presenter ----------------------------------------------------------------------------------------
class CV:
    def __init__(self):
        self.out, self.input, self.busy, self.history, self.status, self.prompt = [], "", False, [], "", ""
        self.cleared = 0

    def set_identity(self, *a): pass
    def set_prompt(self, t): self.prompt = t
    def append(self, text, kind): self.out.append((kind, text))
    def clear_output(self): self.cleared += 1
    def set_input(self, t): self.input = t
    def set_busy(self, b): self.busy = b
    def set_status(self, t): self.status = t
    def show_history(self, items): self.history = items
    def set_history_visible(self, v): self.shown = v
    def close_window(self): pass
    def set_cancellable(self, on): self.cancellable = on
    def set_expandable(self, on): self.expandable = on
    def set_copyable(self, on): self.copyable = on
    def copy_text(self, t): self.copied = t

    def texts(self, kind=None):
        return [t for k, t in self.out if kind is None or k == kind]


class Confirms:
    def __init__(self, ok=True, typed=None):
        self.specs, self.ok, self.typed = [], ok, typed

    def __call__(self, spec, accepted):
        self.specs.append(spec)
        if self.ok and (spec.expected is None or spec.expected == self.typed):
            accepted()


def mk_presenter(proxy, env="dev", confirm=None, limit=10_000, store=None):
    c, log = mk_console(proxy, env=env)
    v, conf = CV(), confirm or Confirms()
    p = ConsolePresenter(v, c, lambda f, cb: cb(f.result(TIMEOUT)), c.profile, store or HistoryStore(None), conf, limit=limit)
    p.on_opened()
    return p, v, conf, c


def test_presenter_runs_commands_shows_replies_and_walks_the_history(proxy, raw, prefix):
    p, v, conf, c = mk_presenter(proxy)
    k = (prefix + b"p:k").decode()
    try:
        p.on_submit(f'SET {k} "hello world"')
        p.on_submit(f"GET {k}")
        assert v.texts("reply") == ["OK", '"hello world"'] and v.status.endswith(" ms") and v.input == ""
        assert v.texts("cmd")[1].endswith(f"> GET {k}") and conf.specs == []
        p.on_raw_changed(True)
        p.on_submit(f"GET {k}")
        assert v.texts("reply")[-1] == "hello world"
        p.on_history_step(True, "draft")
        assert v.input == f"GET {k}"
        p.on_history_step(True, "")
        p.on_history_step(True, "")
        assert v.input.startswith("SET")
        p.on_history_step(False, "")
        p.on_history_step(False, "")
        p.on_history_step(False, "")
        assert v.input == "draft"                                        # walking past the newest line restores what was typed
        p.on_history_search("get")
        assert len(v.history) == 1 and v.history[0].startswith("GET")
        p.on_history_pick(v.history[0])
        assert v.input == v.history[0]
        p.on_submit("clear")
        assert v.cleared == 1
        p.on_submit("help")
        assert "redis-cli" in v.out[-1][1]
        p.on_submit("SELECT 4")
        assert v.prompt.endswith("[4]> ")
        p.on_submit("SELECT 15")
    finally:
        raw.delete(k)
        p.on_closed()


def test_presenter_parse_errors_unsupported_commands_and_masking(proxy, tmp_path):
    store = HistoryStore(tmp_path / "h.jsonl")
    p, v, conf, c = mk_presenter(proxy, store=store)
    try:
        sent = []
        real = c.run
        c.run = lambda a, *x: (sent.append(a), real(a, *x))[1]
        p.on_submit('GET "unclosed')
        assert "(error) Invalid argument(s)" in v.texts("error")[0] and sent == [] and store.items() == []
        p.on_submit("MONITOR")
        p.on_submit("subscribe news")
        assert len(v.texts("warn")) == 2 and sent == []
        p.on_submit("AUTH user hunter2")
        assert not any("hunter2" in t for _, t in v.out) and store.items()[-1] == "AUTH ****** ******"
        assert "hunter2" not in (tmp_path / "h.jsonl").read_text()
        assert sent == [[b"AUTH", b"user", b"hunter2"]]                    # the server got the real text, the screen did not
    finally:
        p.on_closed()


def test_presenter_dangerous_commands_need_the_environment_confirmation(proxy, raw, prefix):
    k = (prefix + b"p:dz").decode()
    raw.set(k, b"v")
    try:
        # prod: typed name; a cancelled or wrongly typed confirmation sends nothing
        for conf in (Confirms(ok=False), Confirms(ok=True, typed="wrong")):
            p, v, conf, c = mk_presenter(proxy, "prod", conf)
            p.on_submit(f"KEYS {k}*")
            assert conf.specs[0].expected == "con" and conf.specs[0].destructive and conf.specs[0].decision
            assert v.texts("reply") == [] and c.connected is False                         # never even connected
            p.on_closed()
        p, v, conf, c = mk_presenter(proxy, "prod", Confirms(typed="con"))
        p.on_submit(f"KEYS {k}*")
        assert v.texts("reply") == [f'1) "{k}"']
        p.on_closed()
        p, v, conf, c = mk_presenter(proxy, "stage")
        p.on_submit(f"KEYS {k}*")
        assert conf.specs[0].expected is None and "KEYS" in conf.specs[0].body and len(v.texts("reply")) == 1
        p.on_closed()
        p, v, conf, c = mk_presenter(proxy, "dev")
        p.on_submit(f"KEYS {k}*")
        assert conf.specs == [] and len(v.texts("reply")) == 1                              # dev: nothing to confirm
        p.on_closed()
        p, v, conf, c = mk_presenter(proxy, "prod")
        p.on_submit(f"GET {k}")
        assert conf.specs == [] and v.texts("reply") == ['"v"']                              # not on the list: no prompt
        p.on_closed()
    finally:
        raw.delete(k)


def test_presenter_warns_before_reading_a_whole_big_collection(proxy, raw, prefix):
    s, l = (prefix + b"p:set").decode(), (prefix + b"p:list").decode()
    raw.sadd(s, *[b"m%d" % i for i in range(8)])
    raw.rpush(l, *[b"e%d" % i for i in range(8)])
    try:
        p, v, conf, c = mk_presenter(proxy, Confirms(ok=False), limit=5) if False else mk_presenter(proxy, confirm=Confirms(ok=False), limit=5)
        p.on_submit(f"SMEMBERS {s}")
        assert "all 8 items" in conf.specs[0].body and conf.specs[0].title == "Large read" and v.texts("reply") == []
        p.on_submit(f"LRANGE {l} 0 -1")
        assert len(conf.specs) == 2 and v.texts("reply") == []
        p.on_submit(f"LRANGE {l} 0 2")                                                       # a bounded read needs no warning
        assert len(conf.specs) == 2 and len(v.texts("reply")) == 1
        p.on_closed()
        p, v, conf, c = mk_presenter(proxy, confirm=Confirms(ok=True), limit=5)
        p.on_submit(f"SMEMBERS {s}")
        assert len(conf.specs) == 1 and v.texts("reply")[0].count("\n") == 7                 # accepted: sent
        p.on_closed()
        p, v, conf, c = mk_presenter(proxy, confirm=Confirms(ok=False), limit=100)
        p.on_submit(f"SMEMBERS {s}")
        assert conf.specs == [] and len(v.texts("reply")) == 1                               # under the limit: no warning
        p.on_closed()
    finally:
        raw.delete(s, l)


def test_presenter_reports_loss_and_closes_its_connection(proxy):
    p, v, conf, c = mk_presenter(proxy)
    p.on_submit("PING")
    proxy.arm(lambda cmd: cmd[0].upper() == b"PING", "drop")
    p.on_submit("PING")
    assert "may or may not have been applied" in v.texts("error")[-1]
    p.on_submit("PING")
    assert v.texts("reply")[-1] == "PONG"
    proxy.kill_all()
    p.on_submit("PING")
    assert "reconnected" in v.texts("warn")[-1] and v.texts("reply")[-1] == "PONG"
    p.on_closed()
    p.on_submit("PING")
    assert len(v.texts("reply")) == 3                                                        # closed: ignored


# ---- the formatted view against the real redis-cli ------------------------------------------------------
import shutil
import subprocess

SCRIPTS = ['return {1,{2,{3,"x"}},"y",{}}', 'redis.setresp(3); return {map={a=1,b={map={c=2,d={1,2}}}}}',
           'redis.setresp(3); return {double=1.5}', 'redis.setresp(3); return {map={}}',
           'redis.setresp(3); return {1,{map={x=1}},{map={k={1,2,3}}}}', 'redis.setresp(3); return {map={a={},b={map={}}}}',
           'redis.setresp(3); local m={} for i=1,10 do m["k"..i]=(i==10) and {1,2} or i end return {map=m}',
           'redis.setresp(3); local m={} for i=1,10 do m["k"..i]=i end return {map={a={map=m}}}',
           'return {"a b","\\0\\255",{},12,false}']


@pytest.mark.skipif(shutil.which("redis-cli") is None, reason="needs redis-cli")
@pytest.mark.parametrize("script", SCRIPTS)
def test_formatted_output_equals_redis_cli(proxy, script):
    c, _ = mk_console(proxy, resp="3")
    try:
        r = c.run([b"EVAL", script.encode(), b"0"]).result(TIMEOUT)
        theirs = subprocess.run(["redis-cli", "-3", "-p", str(proxy.port), "-n", "15", "--no-raw", "EVAL", script, "0"],
                                capture_output=True, timeout=20).stdout.decode().rstrip("\n")
        mine = render(r.reply).text
        if "k1" in script:                                   # a map's order is the server's: compare as sets of lines
            assert sorted(mine.splitlines()) == sorted(theirs.splitlines())
        else:
            assert mine == theirs
    finally:
        c.close()


# ---- slice E2 ---------------------------------------------------------------------------------------------
def test_render_full_lifts_the_cut_but_stays_bounded():
    from kelid.domain.console_render import FULL_BULK
    big = b"z" * (MAX_BULK + 1000)
    r = render(big, full=True)
    assert not r.truncated and "not shown" not in r.text and len(r.text) > MAX_BULK
    many = render([b"x"] * (MAX_LINES + 50), full=True)
    assert not many.truncated and many.text.count("\n") == MAX_LINES + 49
    assert render(b"y" * (FULL_BULK + 5), full=True).truncated                      # a limit remains
    assert render(big, raw=True, full=True).truncated is False


def test_blocking_commands_are_told_apart_and_subscriptions_stay_refused():
    from kelid.domain.safety import is_blocking, unsupported_reason
    assert is_blocking([b"blpop", b"q", b"0"]) and is_blocking([b"XREAD", b"BLOCK", b"0", b"STREAMS", b"s", b"$"])
    assert is_blocking([b"WAIT", b"1", b"0"]) and not is_blocking([b"LPOP", b"q"]) and not is_blocking([b"XREAD", b"STREAMS", b"s", b"0"])
    assert unsupported_reason([b"BLPOP", b"q", b"0"]) == "" and "takes over" in unsupported_reason([b"monitor"])


def test_copy_as_redis_cli_never_carries_a_secret_and_keeps_every_byte():
    from kelid.domain.redis_cli_line import redis_cli_line
    prof = ConnectionProfile(name="x", env="dev", host="h.example", port=6380, db=2, username="me", tls=True)
    assert redis_cli_line(prof, [b"SET", b"k", b"a b"]) == "redis-cli -h h.example -p 6380 --user me --tls -n 2 SET k 'a b'"
    line = redis_cli_line(prof, [b"AUTH", b"me", b"hunter2"])
    assert "hunter2" not in line and "******" in line
    odd = redis_cli_line(prof, [b"SET", b"k", b"a\x00b\n"])
    assert odd.startswith("printf '%s\\n' ") and "\\x00" in odd and odd.endswith("-n 2")


def test_a_blocking_pop_can_be_cancelled_and_nothing_is_lost(proxy, raw, prefix):
    q = (prefix + b"c:q").decode()
    c, _ = mk_console(proxy)
    try:
        fut = c.run([b"BLPOP", q.encode(), b"0"], True)
        wait_for(lambda: c._waiting, 3)
        assert c.cancel() is True
        r = fut.result(TIMEOUT)
        assert r.kind == "cancelled" and "drops the wait" in r.text
        time.sleep(0.3)                                                                # the server sees the close
        raw.rpush(q, b"item")                                                          # pushed after the cancel: still there
        assert run(c, "PING").reply in (b"PONG", "PONG") and raw.llen(q) == 1
        assert c.cancel() is False                                                      # nothing waiting now
    finally:
        raw.delete(q)
        c.close()


def test_a_blocking_pop_returns_when_an_element_arrives(proxy, raw, prefix):
    q = (prefix + b"c:q2").decode()
    c, _ = mk_console(proxy)
    try:
        fut = c.run([b"BLPOP", q.encode(), b"5"], True)
        wait_for(lambda: c._waiting, 3)
        raw.rpush(q, b"hello")
        r = fut.result(TIMEOUT)
        assert r.kind == "reply" and r.reply[1] == b"hello"
    finally:
        raw.delete(q)
        c.close()


def test_presenter_cancel_button_flow(proxy, raw, prefix):
    q = (prefix + b"c:q3").decode()
    c, _ = mk_console(proxy)
    v, results = CV(), []
    p = ConsolePresenter(v, c, lambda f, cb: results.append((f, cb)), c.profile, HistoryStore(None), Confirms())
    p.on_opened()
    try:
        p.on_submit(f"BLPOP {q} 0")
        assert v.busy and v.cancellable is True
        wait_for(lambda: c._waiting, 3)
        p.on_cancel()
        f, cb = results[-1]
        cb(f.result(TIMEOUT))
        assert v.cancellable is False and not v.busy and any("Cancelled" in t for t in v.texts("warn"))
        assert "Cancelling…" in v.texts("info")
    finally:
        p.on_closed()


def test_presenter_runs_several_lines_in_order_and_stops_at_the_first_failure(proxy, raw, prefix):
    k = (prefix + b"c:m").decode()
    p, v, conf, c = mk_presenter(proxy)
    try:
        p.on_submit(f"SET {k} 1\n\nINCR {k}\nGET {k}")
        assert v.texts("reply") == ["OK", "(integer) 2", '"2"'] and "Running 3 lines" in v.texts("info")[-1]
        p.on_submit(f"INCR {k}\nNOSUCHCMD\nGET {k}")
        assert v.texts("error")[-1].startswith("(error) ERR unknown command")
        assert "Stopped: 1 more line(s) were not run." in v.texts("warn")
        assert raw.get(k) == b"3" and v.texts("reply")[-1] == "(integer) 3"            # the third line never ran
        p.on_submit('GET "bad\nGET x')                                                  # a parse error also stops
        assert any("Stopped" in t for t in v.texts("warn")[1:])
    finally:
        raw.delete(k)
        p.on_closed()


def test_presenter_declining_a_dangerous_line_stops_the_rest(proxy, raw, prefix):
    k = (prefix + b"c:d").decode()
    p, v, conf, c = mk_presenter(proxy, "stage", Confirms(ok=False))
    try:
        p.on_submit(f"SET {k} 1\nKEYS {k}*\nSET {k} 2")
        assert raw.get(k) == b"1" and "Not sent." in v.texts("info") and "Stopped: 1 more line(s) were not run." in v.texts("warn")
    finally:
        raw.delete(k)
        p.on_closed()


def test_presenter_show_all_and_copy(proxy, raw, prefix):
    k = (prefix + b"c:big").decode()
    raw.set(k, b"q" * (MAX_BULK + 500))
    p, v, conf, c = mk_presenter(proxy)
    try:
        p.on_submit(f"GET {k}")
        assert v.expandable is True and "not shown" in v.texts("reply")[0]
        p.on_show_all()
        assert len(v.texts("reply")[-1]) > MAX_BULK + 400 and "not shown" not in v.texts("reply")[-1] and v.expandable is False
        p.on_submit("PING")
        assert v.expandable is False
        p.on_copy_cli()
        assert v.copied.startswith("redis-cli -h 127.0.0.1 -p ") and v.copied.endswith("-n 15 PING")
    finally:
        raw.delete(k)
        p.on_closed()


# ---- editable danger list (SAFE-010) ------------------------------------------------------------------
def test_danger_list_parsing_and_effective_list():
    from kelid.domain.safety import DEFAULT_DANGEROUS, dangerous_text, effective_dangerous, parse_dangerous
    assert parse_dangerous("config  set\n# note\n\nflushall  # wipes\nCONFIG SET") == (["CONFIG SET", "FLUSHALL"], [])
    entries, errors = parse_dangerous("a b c\nok\nnaïve")
    assert entries == ["OK"] and len(errors) == 2 and errors[0].startswith("Line 1:") and errors[1].startswith("Line 3:")
    assert effective_dangerous(None) == DEFAULT_DANGEROUS and effective_dangerous([]) == ()
    assert effective_dangerous(["CONFIG SET", "del"]) == (("CONFIG", "SET"), ("DEL",))
    assert parse_dangerous(dangerous_text(None))[0] == [" ".join(e) for e in DEFAULT_DANGEROUS]


def test_server_form_stores_the_default_as_none_and_a_changed_list_as_is():
    from kelid.domain.safety import dangerous_text
    from kelid.ui.server_dialog_presenter import ServerForm, form_from_profile, validate
    base = dict(name="n", dangerous=dangerous_text(None))
    p, err = validate(ServerForm(**base))
    assert not err and p.dangerous_commands is None                                 # untouched default: follows future defaults
    p, err = validate(ServerForm(name="n", dangerous="DEL\nconfig set"))
    assert p.dangerous_commands == ["DEL", "CONFIG SET"] and form_from_profile(p).dangerous == "DEL\nCONFIG SET"
    p, err = validate(ServerForm(name="n", dangerous=""))
    assert p.dangerous_commands == []                                               # an empty list guards nothing, on purpose
    p, err = validate(ServerForm(name="n", dangerous="a b c"))
    assert p is None and "dangerous" in err
    from kelid.domain.profile import ConnectionProfile
    assert ConnectionProfile.from_dict(ConnectionProfile(name="x", dangerous_commands=["DEL"]).to_dict()).dangerous_commands == ["DEL"]
    assert ConnectionProfile.from_dict({"name": "old"}).dangerous_commands is None  # a profile saved before this field


def test_console_uses_the_profiles_own_danger_list(proxy, raw, prefix):
    k = (prefix + b"c:dl").decode()
    p, v, conf, c = mk_presenter(proxy, "stage")
    c.profile.dangerous_commands = ["SET"]
    try:
        p.on_submit(f"SET {k} 1")
        assert len(conf.specs) == 1 and "SET" in conf.specs[0].body                 # now guarded
        p.on_submit(f"KEYS {k}*")
        assert len(conf.specs) == 1                                                 # no longer on the list
        c.profile.dangerous_commands = []
        p.on_submit(f"SET {k} 2")
        assert len(conf.specs) == 1
    finally:
        raw.delete(k)
        p.on_closed()
