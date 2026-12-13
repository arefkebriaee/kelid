"""CommandGate policy, wire guard, write switch and log tagging (ADR-0017, -0021). Live parts use port 6391 only
and send no write: every write here is refused before the socket."""
import pytest

from kelid.domain.profile import ConnectionProfile
from kelid.services.command_gate import ALLOWED, WRITE_ALLOWED, CommandGate, CommandNotAllowed
from kelid.services.command_log import CommandLog
from kelid.services.session import Session

WRITES = ["SET", "HSET", "HDEL", "LPUSH", "RPUSH", "LINSERT", "LSET", "LREM", "SADD", "SREM", "ZADD", "ZREM",
          "WATCH", "UNWATCH", "MULTI", "EXEC", "DISCARD"]
NEVER = ["EVAL", "EVAL_RO", "FUNCTION", "FLUSHALL", "FLUSHDB", "DEL", "UNLINK", "CONFIG", "SHUTDOWN", "DEBUG",
         "KEYS", "SUBSCRIBE", "PUBLISH", "SCRIPT", "MIGRATE", "RESTORE", "APPEND", "SETRANGE", "INCR", "EXPIRE",
         "RENAME", "COPY", "MOVE", "SWAPDB", "SLAVEOF", "REPLICAOF", "ACL", "MODULE", "BGSAVE", "XADD", "NOSUCH"]


def test_read_only_gate_refuses_every_write_and_unknown_command():
    g = CommandGate()
    for c in WRITES + NEVER + ["GET", "LINDEX", "ZSCORE", "HGETALL"]:
        with pytest.raises(CommandNotAllowed):
            g.check((c, b"k"))
    for c in ALLOWED:
        g.check((c.lower(), b"k"))


def test_enabling_writes_admits_only_the_typed_registry():
    g = CommandGate(write_enabled=True)
    for c in WRITES + ["GET", "LINDEX", "ZSCORE"]:
        g.check((c, b"k"))
    for c in NEVER:
        with pytest.raises(CommandNotAllowed):
            g.check((c, b"k"))
    g.set_write_enabled(False)
    with pytest.raises(CommandNotAllowed):
        g.check(("SET", b"k", b"v"))


def test_evalsha_only_for_a_pinned_digest():
    g = CommandGate(write_enabled=True, pinned_scripts=frozenset({"abc123"}))
    g.check(("EVALSHA", b"ABC123", b"1", b"k"))
    for sha in (b"deadbeef", b""):
        with pytest.raises(CommandNotAllowed):
            g.check(("EVALSHA", sha, b"1", b"k"))
    with pytest.raises(CommandNotAllowed):
        g.check(("EVALSHA",))
    with pytest.raises(CommandNotAllowed):
        CommandGate(pinned_scripts=frozenset({"abc123"})).check(("EVALSHA", b"abc123", b"1", b"k"))


def test_wire_guard_allows_only_connection_setup_extras():
    g = CommandGate()
    for a in (("HELLO", 3), ("AUTH", "u", "p"), ("SELECT", 2), ("CLIENT SETINFO", "LIB-NAME", "x"),
              ("CLIENT", "SETNAME", "x"), ("CLIENT", "MAINT_NOTIFICATIONS", "ON")):
        g.check_wire(a)
    for a in (("CLIENT", "KILL", "ID", "1"), ("CLIENT KILL", "ID", "1"), ("CLIENT", "NO-EVICT", "on"), ("MULTI",)):
        with pytest.raises(CommandNotAllowed):
            g.check_wire(a)


def test_write_registry_is_exact():
    assert WRITE_ALLOWED.isdisjoint({"DEL", "UNLINK", "RENAME", "EXPIRE", "PERSIST", "FLUSHALL"})


def _session(env="dev", name="stage"):
    return Session(ConnectionProfile(name=name, host="127.0.0.1", port=6391, db=15, env=env), lambda: None)


def test_prod_needs_the_typed_name_to_enable_writes_and_off_needs_nothing():
    s = _session("prod", "kelid-prod")
    try:
        for typed in (None, "", "prod", "KELID-PROD"):
            with pytest.raises(PermissionError):
                s.set_write_enabled(True, typed).result(5)
        assert not s.gate.write_enabled
        assert s.set_write_enabled(True, "kelid-prod").result(5) is True
        assert s.set_write_enabled(False).result(5) is False
    finally:
        s.close()


def test_non_prod_enables_without_typing():
    s = _session("dev")
    try:
        assert s.set_write_enabled(True).result(5) is True
    finally:
        s.close()


def test_sessions_start_read_only_whatever_the_profile_says():
    for ro in (True, False):
        s = Session(ConnectionProfile(name="x", host="127.0.0.1", port=6391, read_only=ro), lambda: None)
        assert not s.gate.write_enabled
        s.close()


def test_wire_blocks_redis_py_transactions_on_a_read_only_session():
    """redis-py's own MULTI/EXEC never passes Session._exec; the transport guard must stop it."""
    s = _session()
    try:
        s.connect().result(10)
        before = s.log.write_count
        pipe = s._client.pipeline()            # transaction=True wraps the commands in MULTI ... EXEC
        pipe.execute_command("GET", "kelid:gate:none")
        with pytest.raises(CommandNotAllowed):
            pipe.execute()
        with pytest.raises(CommandNotAllowed):
            s._client.execute_command("SET", "kelid:gate:none", "x")
        assert s.log.write_count == before     # nothing reached the transport log
    finally:
        s.close()


def test_write_entries_are_tagged_and_become_unknown_when_the_reply_is_lost():
    log = CommandLog()
    with log.write_op(7):
        t = log.begin(("SET", b"k", b"v"))
    t2 = log.begin(("GET", b"k"))
    log.end(t, False, "disconnected")
    log.end(t2, False, "disconnected")
    w, r = log.snapshot()
    assert (w.op_id, w.origin, w.status) == (7, "write", "unknown")
    assert (r.op_id, r.origin, r.status) == (None, "read", "error")
    with log.write_op(8):
        log.begin(("SET", b"k", b"v"))
    log.close()
    assert log.snapshot()[-1].status == "unknown"


def test_eval_only_with_a_pinned_body():
    import hashlib

    body = b"return 1"
    g = CommandGate(write_enabled=True, pinned_scripts=frozenset({hashlib.sha1(body).hexdigest()}))
    g.check(("EVAL", body, b"0"))
    for bad in (b"return 2", b"", body + b" "):
        with pytest.raises(CommandNotAllowed):
            g.check(("EVAL", bad, b"0"))
    with pytest.raises(CommandNotAllowed):
        g.check(("EVAL",))
    with pytest.raises(CommandNotAllowed):
        CommandGate(pinned_scripts=frozenset({hashlib.sha1(body).hexdigest()})).check(("EVAL", body, b"0"))


def test_script_digests_are_pinned():
    """Changing a script body changes its digest: this fails on purpose so the change is reviewed (ADR-0020)."""
    from kelid.domain import scripts

    assert scripts.sha1(scripts.SET_STRING_CAS) == "3f47bdfdbdf95bf920887e99bf4f628e4f9dfc28"
