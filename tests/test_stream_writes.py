"""Stream writes and Publish (FR-STM-003, -004, -009, FR-PUB-003). Port 6391 only, db 15, unique prefix."""
import os
import time
import uuid

import pytest
import redis

from kelid.domain import write_results as wr
from kelid.domain.profile import ConnectionProfile
from kelid.domain.write_commands import Publish, StreamAck, StreamAdd, StreamDelete, Trim, plan
from kelid.services.audit_log import MemoryAudit
from kelid.services.command_gate import CommandGate, CommandNotAllowed
from kelid.services.session import Session

HOST, PORT = os.environ.get("KELID_TEST_REDIS", "127.0.0.1:6391").split(":")
PERSIAN = "سلام".encode()
BIN = b"a\x00b\xff"


@pytest.fixture
def env():
    admin = redis.Redis(HOST, int(PORT), db=15, socket_connect_timeout=1)
    try:
        admin.ping()
    except redis.exceptions.ConnectionError:
        pytest.skip("no throwaway Redis on KELID_TEST_REDIS")
    prefix = f"kelid-sw:{uuid.uuid4().hex}:".encode()
    audit = MemoryAudit()
    s = Session(ConnectionProfile(name="t", host=HOST, port=int(PORT), db=15, command_timeout=120), lambda: None, audit=audit)
    s.connect().result(10)
    yield s, admin, prefix, audit
    s.close()
    keys = list(admin.scan_iter(match=prefix + b"*"))
    if keys:
        admin.delete(*keys)


def run(s, cmd):
    return s.write(cmd).result(10)


def entries(admin, key):
    admin.response_callbacks.pop("XRANGE", None)
    return [(i, tuple(f)) for i, f in admin.execute_command("XRANGE", key, "-", "+")]


# ---- plans and gate -------------------------------------------------------------------------------------------------
def test_plans_are_the_exact_commands():
    assert plan(StreamAdd(b"k", ((b"f", b"v"),))).steps == ((b"XADD", b"k", b"NOMKSTREAM", b"*", b"f", b"v"),)
    p = plan(StreamAdd(b"k", ((b"f", b"v"),), trim=Trim("MAXLEN", b"10", approx=True)))
    assert p.steps[0][3:6] == (b"MAXLEN", b"~", b"10") and p.destructive and "cannot be restored" in p.note
    assert plan(StreamDelete(b"k", b"1-1")).steps == ((b"XDEL", b"k", b"1-1"),) and plan(StreamDelete(b"k", b"1-1")).destructive
    assert plan(Publish(b"c", b"")).steps == ((b"PUBLISH", b"c", b""),) and not plan(Publish(b"c", b"x")).destructive


@pytest.mark.parametrize("make", [
    lambda: StreamAdd(b"k", ()), lambda: StreamAdd(b"k", ((b"f", b"v"),), entry_id=b"x"),
    lambda: Trim("MAXLEN", b"0"), lambda: Trim("MINID", b"*"), lambda: StreamDelete(b"k", b"*"),
    lambda: StreamAck(b"k", b"g", ()), lambda: StreamAck(b"k", b"g", ((b"1-1", b"c", 1),) * 501),
    lambda: Publish(b"", b"x")])
def test_bad_commands_are_refused_before_anything_is_sent(make):
    with pytest.raises(ValueError):
        make()


def test_gate_allows_only_the_guarded_shapes():
    gate = CommandGate(write_enabled=True)
    gate.check((b"XDEL", b"k", b"1-1"))
    gate.check((b"PUBLISH", b"c", b"m"))
    gate.check((b"XADD", b"k", b"NOMKSTREAM", b"*", b"f", b"v"))
    for bad in [(b"XADD", b"k", b"*", b"f", b"v"), (b"XDEL", b"k", b"1-1", b"2-2"), (b"PUBLISH", b"c"),
                (b"XACK", b"k", b"g", b"1-1"), (b"XTRIM", b"k", b"MAXLEN", b"0")]:
        with pytest.raises(CommandNotAllowed):
            gate.check(bad)
    with pytest.raises(CommandNotAllowed):
        CommandGate(write_enabled=False).check((b"PUBLISH", b"c", b"m"))


# ---- live -----------------------------------------------------------------------------------------------------------
def test_add_keeps_order_repeats_and_bytes(env):
    s, admin, prefix, audit = env
    key = prefix + PERSIAN + BIN
    admin.xadd(key, {"seed": "1"})
    got = run(s, StreamAdd(key, ((b"f", BIN), (b"f", PERSIAN), (BIN, b""))))
    assert isinstance(got, wr.EntryAdded)
    assert entries(admin, key)[-1] == (got.entry_id, (b"f", BIN, b"f", PERSIAN, BIN, b""))
    assert audit.lines[-1]["command"] == "StreamAdd" and "سلام" not in str(audit.lines[-1]["value_sha256"])


def test_add_never_creates_a_stream_and_reports_wrong_type_and_old_ids(env):
    s, admin, prefix, _ = env
    assert isinstance(run(s, StreamAdd(prefix + b"gone", ((b"f", b"v"),))), wr.Missing)
    assert not admin.exists(prefix + b"gone")
    admin.set(prefix + b"str", "x")
    assert run(s, StreamAdd(prefix + b"str", ((b"f", b"v"),))).code == "WRONGTYPE"
    admin.xadd(prefix + b"s", {"a": "1"}, id="5-5")
    old = run(s, StreamAdd(prefix + b"s", ((b"f", b"v"),), entry_id=b"1-1"))
    assert isinstance(old, wr.Rejected) and admin.xlen(prefix + b"s") == 1


def test_add_with_trim(env):
    s, admin, prefix, _ = env
    key = prefix + b"trim"
    for i in range(5):
        admin.xadd(key, {"i": i})
    run(s, StreamAdd(key, ((b"f", b"v"),), trim=Trim("MAXLEN", b"2")))
    assert admin.xlen(key) == 2


def test_delete_one_entry_then_it_is_gone(env):
    s, admin, prefix, _ = env
    key = prefix + b"del"
    sid = admin.xadd(key, {"a": "1"})
    assert run(s, StreamDelete(key, sid)) == wr.EntryDeleted(1, 1)
    assert run(s, StreamDelete(key, sid)).count == 0
    assert admin.exists(key)                                     # an empty stream stays


def test_ack_leaves_an_entry_that_changed_hands(env):
    s, admin, prefix, _ = env
    key = prefix + b"ack"
    a, b = admin.xadd(key, {"a": "1"}), admin.xadd(key, {"b": "2"})
    admin.xgroup_create(key, "g", id="0")
    admin.xreadgroup("g", "one", {key: ">"})
    admin.xclaim(key, "g", "two", 0, [b])                        # claimed after "one" listed it
    got = run(s, StreamAck(key, b"g", ((a, b"one", 1), (b, b"one", 1))))
    assert (got.acked, got.asked) == (1, 2)
    assert [p["message_id"] for p in admin.xpending_range(key, "g", "-", "+", 10)] == [b]
    assert isinstance(run(s, StreamAck(key, b"nope", ((b, b"two", 2),))), wr.GroupMissing)
    assert isinstance(run(s, StreamAck(prefix + b"none", b"g", ((b, b"two", 2),))), wr.Missing)


def test_publish_reaches_a_subscriber_with_identical_bytes(env):
    s, admin, prefix, _ = env
    channel = prefix + PERSIAN
    assert run(s, Publish(channel, BIN)).receivers == 0
    sub = admin.pubsub()
    sub.subscribe(channel)
    assert sub.get_message(timeout=5)["type"] == "subscribe"
    assert run(s, Publish(channel, BIN)).receivers == 1
    deadline = time.monotonic() + 5
    message = None
    while message is None and time.monotonic() < deadline:
        message = sub.get_message(timeout=1)
    sub.close()
    assert message["data"] == BIN and message["channel"] == channel


@pytest.mark.parametrize("state, code", [("oom", "OOM"), ("replica", "READONLY")])
def test_refusals_are_named(env, state, code):
    s, admin, prefix, _ = env
    admin.xadd(prefix + b"r", {"a": "1"})
    try:
        if state == "oom":
            admin.config_set("maxmemory", "1")
        else:
            admin.execute_command("REPLICAOF", "127.0.0.1", "1")
        got = run(s, StreamAdd(prefix + b"r", ((b"f", b"v"),)))
    finally:
        admin.config_set("maxmemory", "0")
        admin.execute_command("REPLICAOF", "NO", "ONE")
    assert isinstance(got, wr.Rejected) and got.code == code


def test_no_permission_is_named(env):
    s, admin, prefix, _ = env
    user = f"kelid-sw-{uuid.uuid4().hex[:8]}"
    admin.execute_command("ACL", "SETUSER", user, "on", ">pw", "~*", "&*", "+@all", "-publish")
    other = Session(ConnectionProfile(name="t2", host=HOST, port=int(PORT), db=15, username=user), lambda: "pw")
    try:
        other.connect().result(10)
        got = run(other, Publish(b"c", b"m"))
        assert isinstance(got, wr.Rejected) and got.code == "NOPERM"
    finally:
        other.close()
        admin.execute_command("ACL", "DELUSER", user)
