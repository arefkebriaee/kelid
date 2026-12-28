"""Stream types, parsers and gate shapes (V1-B). No server needed."""
import pytest

from kelid.domain import streams as st
from kelid.services.command_gate import CommandGate, CommandNotAllowed

U = st.UINT64


def test_ids_step_across_the_sequence_boundary():
    assert st.StreamId(5, 0).prev() == st.StreamId(4, U)
    assert st.StreamId(5, U).next() == st.StreamId(6, 0)
    assert st.StreamId(0, 0).prev() is None
    assert st.StreamId(U, U).next() is None
    assert str(st.StreamId.parse(b"7-3")) == "7-3"


def test_bounds_accept_ids_milliseconds_and_utc_dates():
    assert st.parse_bound("  ") == ""
    assert st.parse_bound("1700000000000-2") == "1700000000000-2"
    assert st.parse_bound("1700000000000") == "1700000000000"
    assert st.parse_bound("2023-11-14 22:13:20") == "1700000000000"
    for bad in ("yesterday", "1-x", "1969-01-01", str(U + 1)):
        with pytest.raises(ValueError):
            st.parse_bound(bad)


def test_utc_text_falls_back_to_the_raw_id():
    assert st.StreamId(1700000000000, 0).utc_text() == "2023-11-14 22:13:20.000"
    assert st.StreamId(U, 1).utc_text() == f"{U}-1"


def test_entries_keep_duplicate_and_binary_fields_in_both_shapes():
    reply = [[b"1-0", [b"a", b"1", b"a", b"\xff\x00"]], [b"1-1", {b"k": b"v"}]]
    one, two = st.parse_entries(reply)
    assert one.fields == ((b"a", b"1"), (b"a", b"\xff\x00"))
    assert two.fields == ((b"k", b"v"),)


def test_missing_server_fields_are_none_not_zero():
    s = st.parse_summary(0, [b"length", 0, b"last-generated-id", b"5-0", b"first-entry", None, b"groups", 1])
    assert (s.length, s.first_id, s.entries_added, s.groups) == (0, None, None, 1)
    g = st.parse_groups([{b"name": b"g", b"consumers": 1, b"pending": 2, b"last-delivered-id": b"1-0", b"lag": None}])[0]
    assert g.lag is None and g.pending == 2
    c = st.parse_consumers([[b"name", b"c", b"pending", 3, b"idle", 10]])[0]
    assert c.inactive_ms is None and c.idle_ms == 10
    empty = st.parse_pending_summary([0, None, None, None])
    assert empty.count == 0 and empty.first_id is None and empty.consumers == ()


@pytest.mark.parametrize("args", [
    ("XRANGE", b"k", "-", "+", "COUNT", 10), ("XREVRANGE", b"k", "+", "-", "COUNT", 10),
    ("XINFO", "STREAM", b"k"), ("XINFO", "GROUPS", b"k"), ("XINFO", "CONSUMERS", b"k", b"g"),
    ("XPENDING", b"k", b"g"), ("XPENDING", b"k", b"g", "-", "+", 10),
    ("XPENDING", b"k", b"g", "IDLE", 5, "-", "+", 10, b"c"), ("XLEN", b"k")])
def test_gate_allows_the_bounded_stream_reads(args):
    CommandGate().check(args)


@pytest.mark.parametrize("args", [
    ("XRANGE", b"k", "-", "+"), ("XREVRANGE", b"k", "+", "-"), ("XINFO", "STREAM", b"k", "FULL"),
    ("XINFO", "HELP"), ("XPENDING", b"k", b"g", "-", "+"), ("XPENDING", b"k", b"g", "IDLE", 5),
    ("XREADGROUP", "GROUP", b"g", b"c", "STREAMS", b"k", ">"), ("XACK", b"k", b"g", "1-0"),
    ("XCLAIM", b"k", b"g", b"c", 0, "1-0"), ("XAUTOCLAIM", b"k", b"g", b"c", 0, "0-0")])
def test_gate_refuses_unbounded_and_state_changing_stream_commands(args):
    for writable in (False, True):
        with pytest.raises(CommandNotAllowed):
            CommandGate(write_enabled=writable).check(args)
