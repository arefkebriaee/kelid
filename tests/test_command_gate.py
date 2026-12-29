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
    bounded = {"XRANGE": ("k", "-", "+", "COUNT", 1), "XREVRANGE": ("k", "+", "-", "COUNT", 1),
               "XINFO": ("STREAM", "k"), "XPENDING": ("k", "g")}            # allowed in these forms only
    for c in ALLOWED:
        g.check((c.lower(), *bounded.get(c, ("k",))))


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


def test_sessions_are_writable_whatever_the_profile_says_and_have_no_switch():
    for env in ("prod", "stage", "dev"):
        s = _session(env, "kelid-prod")
        assert s.gate.write_enabled
        assert not hasattr(s, "set_write_enabled")
        s.close()


def test_old_profiles_with_read_only_still_load_and_are_writable():
    p = ConnectionProfile.from_dict({"name": "old", "read_only": True, "preview_writes": False})
    assert p.preview_writes is False and not hasattr(p, "read_only")
    assert ConnectionProfile(name="n").preview_writes is True


def test_wire_blocks_redis_py_transactions_on_a_read_only_session():
    """redis-py's own MULTI/EXEC never passes Session._exec; the transport guard must stop it."""
    s = _session()
    s.gate.set_write_enabled(False)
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


PINNED_DIGESTS = {
    "set_string_cas": "3f47bdfdbdf95bf920887e99bf4f628e4f9dfc28",
    "hash_set_field": "e436ef5d9e8f8ba5754b14cc27879ff72f5117df",
    "hash_del_field": "182bce6ace0a8310daff9de691cb49dd701b8921",
    "create_hash": "83eb9caec61f54b81ea6f3d006c37bdab5a87eb5",
    "set_add": "3291b20f7bd0258be666589fbf6aa3010f96a5aa",
    "set_rem": "964138c5ed35f33c967f4074940827599fe98d9e",
    "zset_add": "ee4db686326a71b5d9234068c43db90c28c557e6",
    "zset_set_score": "f5ddde0917e62d562bab8e2d651871442d4b7951",
    "zset_rem": "9e9f9901f3a75be88e57f841bf08b9b5a09cf619",
    "create_set": "17d262d59f1ef40ca8706141e6516cb93837645e",
    "create_zset": "7727b252c166e3f42054f5e24e489f1479156958",
    "list_set": "4fca3a7c01a30c806553f0758315bb9afeeda14f",
    "list_remove": "010986773e953efa44aab09ac30f08227f2af1f6",
    "list_insert": "f5897f4a027a6db0f52606da52b084dc75fc174d",
    "list_push": "1ef83f86c4957c00a20bb2846281b7911a541737",
    "create_list": "79753ac5a10736a15b80b0d0bb8aea374297d85b",
    "key_unlink": "af0ab9719c36feadf389eecad3f8a7452cb48a80",
    "key_rename": "3ade8021fcb24dce5a56f8b672031ec824f02b74",
    "key_ttl": "e9f260597af8ac14ae1db219972892ee407a87da",
    "key_copy": "c4a2a7bb6d348f3dd5150042d59a37af53f022cb",
    "keys_unlink": "9d3bcb36ae6bb021edd07db133b52b2439f9faa5",
    "stream_ack": "3a4a54d7298436a8b9bc1af92d34f952e88b96ea",
}


def test_script_digests_are_pinned():
    """Changing a script body changes its digest: this fails on purpose so the change is reviewed (ADR-0020)."""
    from kelid.domain import scripts

    assert {k: scripts.sha1(v) for k, v in scripts.SCRIPTS.items()} == PINNED_DIGESTS
    assert scripts.sha1(scripts.SET_STRING_CAS) == "3f47bdfdbdf95bf920887e99bf4f628e4f9dfc28"
    assert scripts.digests() == frozenset(PINNED_DIGESTS.values())          # the gate's registry is exactly this set


def test_only_config_get_databases_is_allowed_from_config():
    g = CommandGate()
    g.check(("CONFIG", "GET", "databases"))
    g.check((b"config", b"get", b"DATABASES"))
    for bad in (("CONFIG", "GET", "*"), ("CONFIG", "GET", "databases", "port"), ("CONFIG", "SET", "databases", "32"),
                ("CONFIG", "GET", "requirepass"), ("CONFIG",)):
        with pytest.raises(CommandNotAllowed):
            g.check(bad)
