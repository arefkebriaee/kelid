"""Deterministic synthetic key generator (bytes) shared by all S1 scripts."""
from __future__ import annotations
from typing import Iterator

FIELDS = (b"profile_data", b"settings_json", b"cart_items_v2", b"preferences_ui")
SVC = (b"auth", b"api", b"web", b"db", b"queue", b"mail", b"cdn", b"jobs")
METRIC = (b"cpu", b"mem", b"rps", b"lat", b"err", b"gc", b"conn", b"disk", b"net", b"up")
ODD_KINDS = 5
BULK = 100_000  # first 100k keys form the single 100k-child folder "bulk:"


def key_at(i: int) -> bytes:
    """Return key number i (unique per i). Mix of delimiters ':' '/' '.', deep paths,
    one 100k-child folder, big folders, binary-ish and Persian names."""
    if i < BULK:
        return b"bulk:%08d" % i
    c = i % 20
    if c < 8:  # 40 %: user:<uid>:<field> (small folders, ~2 leaves each)
        uid = (i // 20) * 2 + (c // 4)
        return b"user:%010d:%s" % (uid, FIELDS[c % 4])
    if c < 11:  # 15 %: one huge flat folder
        return b"session:%032x" % (i * 2654435761)
    if c < 15:  # 20 %: '/' delimiter, depth 4
        return b"cache/region-%d/shard-%d/object-%012d" % (i % 97, i % 89, i)
    if c < 17:  # 10 %: '.' delimiter (flat under default ':/' delimiter set)
        return b"order.%012d.item.metadata" % i
    if c < 19:  # 10 %: deep ':' path
        return b"app:env%d:%s:%s:instance-%09d" % (i % 5, SVC[i % 8], METRIC[i % 10], i)
    k = (i // 20) % ODD_KINDS  # 5 %: odd ones
    if k == 0:
        return ("کاربر:%09d:نام_کاربری" % i).encode()
    if k == 1:
        return b"\x00\xff\x01bin:%09d\x80" % i
    if k == 2:
        return b"a::b::%d" % i          # empty segments
    if k == 3:
        return b"trailing:%d:" % i      # trailing delimiter
    return b"with space:%d:v 1" % i


def gen_keys(n: int, start: int = 0) -> Iterator[bytes]:
    for i in range(start, start + n):
        yield key_at(i)


def gen_chunks(n: int, chunk: int = 10_000) -> Iterator[list[bytes]]:
    for s in range(0, n, chunk):
        yield [key_at(i) for i in range(s, min(n, s + chunk))]


if __name__ == "__main__":
    import sys
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000
    ks = list(gen_keys(n))
    assert len(set(ks)) == n, "keys not unique"
    print("n", n, "unique ok, mean len", sum(map(len, ks)) / n)
    for i in (0, 100_000, 100_008, 100_010, 100_011, 100_015, 100_017, 100_019, 100_039, 100_059, 100_079, 100_099):
        print(i, key_at(i))
