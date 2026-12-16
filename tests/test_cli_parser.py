"""FR-CLI-002: the parser gives the same argument vectors as the real redis-cli (a corpus of more than 500 lines run through
redis-cli itself against a recording socket), plus fixed cases, join round trip and the safety tables."""
import random
import shutil
import socket
import subprocess
import threading

import pytest

from kelid.domain.cli_parser import ParseError, join_args, split_args
from kelid.domain.safety import (DEFAULT_DANGEROUS, dangerous_match, guard_level, unbounded_probe, unsupported_reason)


def parse(s: str):
    try:
        return split_args(s.encode("utf-8", "surrogateescape"))
    except ParseError:
        return None


# ---- fixed cases ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("line,want", [
    ("", []), ("   \t ", []), ("PING", [b"PING"]), ("set a b", [b"set", b"a", b"b"]),
    ('set "a b" c', [b"set", b"a b", b"c"]), ("set 'a b' c", [b"set", b"a b", b"c"]),
    (r'set "\x41\x42"', [b"set", b"AB"]), (r'set "\xZZ"', [b"set", b"xZZ"]), (r'set "a\nb"', [b"set", b"a\nb"]),
    (r'set "\q"', [b"set", b"q"]), (r"set 'a\'b'", [b"set", b"a'b"]), (r"set 'a\nb'", [b"set", b"a\\nb"]),
    (r'set "\\"', [b"set", b"\\"]), (r'set "\""', [b"set", b'"']), ('set ""', [b"set", b""]), ("set ''", [b"set", b""]),
    ("a\tb", [b"a", b"b"]), ('x "a""b"', None), ("x 'a'b", None), ('x "abc', None), ("x 'abc", None), (r'x "abc\"', None),
    ('x a"b c"', [b"x", b"ab c"]), ('x "café"', [b"x", "café".encode()]),
])
def test_split_args_fixed_cases(line, want):
    assert parse(line) == want


def test_join_args_round_trips_any_bytes():
    rnd = random.Random(7)
    for _ in range(300):
        args = [bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 12))) for _ in range(rnd.randrange(1, 5))]
        assert split_args(join_args(args).encode("utf-8", "surrogateescape")) == args


# ---- parity with the real redis-cli ---------------------------------------------------------------------
PIECES = ["a", "abc", '"x y"', "'x y'", r'"\x41"', r'"\xZZ"', r'"\xa"', r'"\\"', r'"\""', r"'\''", r"'\"'", r'"\n\t\r"', r'"\q"',
          '"a"b', "'a'b", '"abc', "'abc", r"\x41", r'a\"b', '"', "'", '""', "''", r'"\x00"', r'"\xff\xfe"', '"é"', "a'b'", 'a"b"',
          r'"a\\"b"', r"'a\\'", '"a b"c d', r"'\x41'", '"a"', "'a'", r'"\a\b"', r'"\\x41"']
SEPS = [" ", "  ", "\t", " \t "]


def corpus(n: int = 640) -> list[str]:
    rnd = random.Random(20261216)
    out = []
    for _ in range(n):
        parts = [rnd.choice(PIECES) for _ in range(rnd.randrange(1, 5))]
        out.append("X " + rnd.choice(SEPS).join(parts))
    return out


def _resp_commands(raw: bytes) -> list[list[bytes]]:
    cmds, i = [], 0
    while i < len(raw):
        assert raw[i:i + 1] == b"*", raw[i:i + 20]
        j = raw.index(b"\r\n", i)
        n, i = int(raw[i + 1:j]), j + 2
        args = []
        for _ in range(n):
            j = raw.index(b"\r\n", i)
            ln = int(raw[i + 1:j])
            args.append(raw[j + 2:j + 2 + ln])
            i = j + 2 + ln + 2
        cmds.append(args)
    return cmds


def _run_redis_cli(lines: list[str]) -> list[list[bytes] | None]:
    """Each line, then a marker line; what redis-cli sent between markers (None: it sent nothing, it refused the line)."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    got = bytearray()

    def serve():
        conn, _ = srv.accept()
        conn.settimeout(20)
        try:
            while True:
                data = conn.recv(65536)
                if not data:
                    return
                got.extend(data)
                for _ in range(data.count(b"\r\n$")):      # one +OK per command is enough for redis-cli to go on
                    pass
                for cmd in _resp_commands_partial(bytes(got), conn):
                    pass
        except OSError:
            return

    answered = [0]

    def _resp_commands_partial(raw: bytes, conn):
        try:
            n = len(_resp_commands(raw))
        except (ValueError, AssertionError):
            return []
        while answered[0] < n:
            conn.sendall(b"+OK\r\n")
            answered[0] += 1
        return []

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    text = "".join(f"{ln}\nMARK{i}\n" for i, ln in enumerate(lines))
    p = subprocess.run(["redis-cli", "-p", str(port)], input=text.encode("utf-8"), capture_output=True, timeout=120)
    srv.close()
    t.join(2)
    assert p.returncode == 0, p.stderr
    cmds = _resp_commands(bytes(got))
    out: list[list[bytes] | None] = []
    cur: list[bytes] | None = None
    marks = 0
    for c in cmds:
        if c[0].startswith(b"MARK"):
            out.append(cur)
            cur, marks = None, marks + 1
        else:
            cur = c
    assert marks == len(lines), (marks, len(lines))
    return out


@pytest.mark.skipif(shutil.which("redis-cli") is None, reason="needs redis-cli")
def test_parser_equals_redis_cli_on_a_corpus():
    lines = corpus()
    assert len(set(lines)) >= 500
    theirs = _run_redis_cli(lines)
    bad = []
    for ln, t in zip(lines, theirs):
        mine = parse(ln)
        if mine != t:
            bad.append((ln, mine, t))
    assert not bad, f"{len(bad)} of {len(lines)} differ, first: {bad[:3]}"


# ---- danger guard and the other policy tables ------------------------------------------------------------
@pytest.mark.parametrize("line,hit", [
    ("FLUSHALL", "FLUSHALL"), ("flushdb async", "FLUSHDB"), ("KEYS *", "KEYS"), ("debug sleep 0", "DEBUG"), ("SHUTDOWN NOSAVE", "SHUTDOWN"),
    ("swapdb 0 1", "SWAPDB"), ("script flush", "SCRIPT FLUSH"), ("FUNCTION FLUSH", "FUNCTION FLUSH"), ("config set maxmemory 1", "CONFIG SET"),
    ("CONFIG REWRITE", "CONFIG REWRITE"), ("cluster failover", "CLUSTER FAILOVER"), ("CLUSTER RESET HARD", "CLUSTER RESET"),
    ("replicaof no one", "REPLICAOF"), ("SLAVEOF 1.2.3.4 6379", "SLAVEOF"), ("acl setuser u on", "ACL SETUSER"), ("ACL DELUSER u", "ACL DELUSER"),
    ("ACL LOAD", "ACL LOAD"), ("ACL SAVE", "ACL SAVE"),
    ("GET a", ""), ("CONFIG GET maxmemory", ""), ("SCRIPT LOAD x", ""), ("ACL WHOAMI", ""), ("CLUSTER INFO", ""), ("SET flushall 1", ""),
])
def test_every_listed_command_is_guarded_and_others_are_not(line, hit):
    assert dangerous_match(split_args(line.encode())) == hit


def test_guard_level_by_environment():
    assert [guard_level(e, "FLUSHALL") for e in ("prod", "stage", "dev", "local", "other")] == ["typed", "confirm", "", "", ""]
    assert guard_level("prod", "") == ""
    assert len(DEFAULT_DANGEROUS) == 18 and len(set(DEFAULT_DANGEROUS)) == 18


def test_unsupported_and_unbounded_helpers():
    for line in ("subscribe c", "MONITOR", "psync ? -1", "SSUBSCRIBE ch"):
        assert unsupported_reason(split_args(line.encode()))
    for line in ("XREAD streams s 0", "GET a", "LPUSH q a", "BLPOP q 0", "xread block 0 streams s $", "BZPOPMIN z 0"):   # E2: waits are allowed
        assert unsupported_reason(split_args(line.encode())) == ""
    assert unbounded_probe(split_args(b"SMEMBERS s")) == [b"SCARD", b"s"]
    assert unbounded_probe(split_args(b"hgetall h")) == [b"HLEN", b"h"]
    assert unbounded_probe(split_args(b"LRANGE l 0 -1")) == [b"LLEN", b"l"]
    assert unbounded_probe(split_args(b"ZRANGE z 0 -1 WITHSCORES")) == [b"ZCARD", b"z"]
    assert unbounded_probe(split_args(b"LRANGE l 0 9")) is None and unbounded_probe(split_args(b"GET k")) is None
