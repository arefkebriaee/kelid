"""R2-A0: Session.write on a real server behind the chaos proxy (ADR-0019, -0021, -0023).
Port 6391 only (through the proxy's own free port); db 15; keys under a unique prefix; only those are deleted."""
import json

import pytest

from kelid.domain import write_results as wr
from kelid.domain.write_commands import SetString, plan
from kelid.services.audit_log import FileAuditSink, MemoryAudit
from test_chaos_proxy import (ChaosProxy, DB, TIMEOUT, mk_session, prefix, proxy, raw, wait_for)  # noqa: F401


def key(prefix, name):
    return prefix + b"w:" + name.encode()


def connected(proxy, audit=None):
    s, sched, states = mk_session(proxy)
    if audit is not None:
        s.audit = audit
    s.connect().result(TIMEOUT)
    return s


def test_plan_is_the_exact_command():
    p = plan(SetString(b"k", b"v\x00\xff", "create", 5000))
    assert p.steps == ((b"SET", b"k", b"v\x00\xff", b"PX", b"5000", b"NX"),)
    assert not p.destructive and plan(SetString(b"k", b"v", "overwrite")).destructive
    assert p.lines() == ['SET "k" "v\\x00\\xff" "PX" "5000" "NX"']
    with pytest.raises(TypeError):
        SetString("k", b"v")


def test_read_only_session_refuses_and_sends_nothing(proxy, raw, prefix):
    k = key(prefix, "ro")
    s = connected(proxy)
    try:
        m = proxy.mark()
        r = s.write(SetString(k, b"v")).result(TIMEOUT)
        assert isinstance(r, wr.NotSent) and "read-only" in r.reason
        assert b"SET" not in proxy.names(m) and raw.exists(k) == 0
    finally:
        s.close()


def test_create_applies_then_refuses_to_overwrite(proxy, raw, prefix):
    k = key(prefix, "create")
    audit = MemoryAudit()
    s = connected(proxy, audit)
    try:
        s.set_write_enabled(True).result(TIMEOUT)
        a = s.write(SetString(k, b"one", "create", 60_000)).result(TIMEOUT)
        assert isinstance(a, wr.Applied) and raw.get(k) == b"one" and 0 < raw.pttl(k) <= 60_000
        e = s.write(SetString(k, b"two", "create")).result(TIMEOUT)
        assert isinstance(e, wr.Exists) and raw.get(k) == b"one"
        o = s.write(SetString(k, b"three", "overwrite")).result(TIMEOUT)
        assert isinstance(o, wr.Applied) and raw.get(k) == b"three" and raw.pttl(k) == -1
        assert [l["result"] for l in audit.lines] == ["Applied", "Exists", "Applied"]
        assert all("one" not in json.dumps(l) and "three" not in json.dumps(l) for l in audit.lines)
        assert all(l["value_sha256"] and l["server"] == "chaos" for l in audit.lines)
        ops = {e.op_id for e in s.log.snapshot() if e.origin == "write"}
        assert ops == {a.op_id, e.op_id, o.op_id}                     # every op id has a logged write command
    finally:
        s.close()
        raw.delete(k)


def test_value_bytes_are_exact(proxy, raw, prefix):
    k = key(prefix, "bytes")
    s = connected(proxy)
    try:
        s.set_write_enabled(True).result(TIMEOUT)
        v = bytes(range(256)) + "سلام‌".encode() + b"\xff\xfe"
        assert isinstance(s.write(SetString(k, v)).result(TIMEOUT), wr.Applied)
        assert raw.get(k) == v
    finally:
        s.close()
        raw.delete(k)


def test_writes_stop_when_switched_off(proxy, raw, prefix):
    k = key(prefix, "off")
    s = connected(proxy)
    try:
        s.set_write_enabled(True).result(TIMEOUT)
        s.set_write_enabled(False).result(TIMEOUT)
        assert isinstance(s.write(SetString(k, b"v")).result(TIMEOUT), wr.NotSent)
        assert raw.exists(k) == 0
    finally:
        s.close()


def test_lost_reply_is_unknown_never_resent_and_verifiable(proxy, raw, prefix):
    k = key(prefix, "unknown")
    s = connected(proxy)
    try:
        s.set_write_enabled(True).result(TIMEOUT)
        m = proxy.mark()
        proxy.arm(lambda c: c[0].upper() == b"SET" and c[1] == k, "drop")       # server applies, reply is lost
        r = s.write(SetString(k, b"applied", "create")).result(TIMEOUT)
        assert isinstance(r, wr.OutcomeUnknown), r
        wait_for(lambda: raw.get(k) == b"applied", what="server applied the write")
        assert proxy.names(m).count(b"SET") == 1                                  # exactly one, no replay
        assert next(e for e in s.log.snapshot() if e.op_id == r.op_id).status == "unknown"
        assert r.op_id in s.ledger.pending()
    finally:
        s.close()
        raw.delete(k)


def test_audit_file_has_one_line_per_write_without_values(proxy, raw, prefix, tmp_path):
    k = key(prefix, "audit")
    sink = FileAuditSink(tmp_path / "audit" / "writes.log")
    s = connected(proxy, sink)
    try:
        s.set_write_enabled(True).result(TIMEOUT)
        s.write(SetString(k, b"secret-value-123")).result(TIMEOUT)
        text = (tmp_path / "audit" / "writes.log").read_text()
        assert len(text.splitlines()) == 1 and "secret-value-123" not in text
        assert (tmp_path / "audit" / "writes.log").stat().st_mode & 0o777 == 0o600
    finally:
        s.close()
        raw.delete(k)


def test_verify_reports_what_is_stored_and_never_writes(proxy, raw, prefix):
    k = key(prefix, "verify")
    s = connected(proxy)
    try:
        cmd = SetString(k, b"new-value", "create")
        for stored, want in ((None, "matches_old"), (b"new-value", "matches_new"), (b"other", "different"),
                             (b"new-valueX", "different")):
            raw.delete(k)
            if stored is not None:
                raw.set(k, stored)
            s.ledger.mark_unknown(7, cmd)
            m = proxy.mark()
            assert s.verify(7).result(TIMEOUT) == want
            assert not {b"SET", b"DEL", b"UNLINK"} & set(proxy.names(m))
            assert 7 not in s.ledger.pending()
        raw.delete(k)
        raw.lpush(k, b"x")                               # another type now
        s.ledger.mark_unknown(8, cmd)
        assert s.verify(8).result(TIMEOUT) == "different"
    finally:
        s.close()
        raw.delete(k)
