"""In-memory key trie (S1 spike result, ADR-0001 candidate). Qt-free.

ref >= 0 is a folder id, ref < 0 is a leaf (~ref = key id). Children keep arrival order until
`sorted_copy` rebuilds the tree in lexicographic order.
"""
from __future__ import annotations

from array import array

CHUNK = 65536
TYPES = ("string", "hash", "list", "set", "zset", "stream", "other")
_TCODE = {t: i for i, t in enumerate(TYPES)}


class KeyStore:
    """Append-only chunked bytes store: one blob + offsets per 64k keys."""

    def __init__(self):
        self.blobs: list[bytes] = []
        self.offs: list[array] = []
        self.pending: list[bytes] = []
        self.n = 0

    def add(self, key: bytes) -> int:
        kid = self.n
        self.pending.append(key)
        self.n += 1
        if len(self.pending) == CHUNK:
            offs = array("I", [0])
            tot = 0
            for k in self.pending:
                tot += len(k)
                offs.append(tot)
            self.blobs.append(b"".join(self.pending))
            self.offs.append(offs)
            self.pending = []
        return kid

    def get(self, kid: int) -> bytes:
        c, i = divmod(kid, CHUNK)
        if c == len(self.blobs):
            return self.pending[i]
        o = self.offs[c]
        return self.blobs[c][o[i]:o[i + 1]]


class _Node:
    __slots__ = ("name", "parent", "row", "kids", "look", "cnt")

    def __init__(self, name, parent, row):
        self.name = name
        self.parent = parent
        self.row = row
        self.kids = array("i")
        self.look = None
        self.cnt = 0


class MemTree:
    def __init__(self, delim: bytes = b":"):
        self.delim = delim
        self.store = KeyStore()
        self.type_codes = array("b")
        self.ttls = array("l")
        self.nodes = [_Node(b"", 0, 0)]

    def add_keys(self, keys, types=None, ttls=None) -> set:
        dirty = set()
        nodes, store, d = self.nodes, self.store, self.delim
        for i, key in enumerate(keys):
            node, fid = nodes[0], 0
            segs = key.split(d) if d else [key]
            for s in segs[:-1]:
                node.cnt += 1
                look = node.look
                if look is None:
                    look = node.look = {}
                nf = look.get(s)
                if nf is None:
                    nf = len(nodes)
                    nodes.append(_Node(s, fid, len(node.kids)))
                    node.kids.append(nf)
                    look[s] = nf
                    dirty.add(fid)
                fid, node = nf, nodes[nf]
            node.cnt += 1
            node.kids.append(~store.add(key))
            self.type_codes.append(_TCODE.get(types[i], 6) if types else 6)
            self.ttls.append(ttls[i] if ttls else -1)
            dirty.add(fid)
        return dirty

    def nchild(self, fid):
        return len(self.nodes[fid].kids)

    def child(self, fid, row):
        ref = self.nodes[fid].kids[row]
        if ref >= 0:
            n = self.nodes[ref]
            return ref, n.name, n.cnt
        key = self.store.get(~ref)
        return ref, key, key

    def meta(self, kid):
        return TYPES[self.type_codes[kid]], self.ttls[kid]

    def parent_of(self, fid):
        n = self.nodes[fid]
        return n.parent, n.row

    def total_keys(self):
        return self.store.n

    def all_keys(self):
        return [self.store.get(i) for i in range(self.store.n)]

    def sorted_copy(self) -> "MemTree":
        order = sorted(range(self.store.n), key=self.store.get)
        t = MemTree(self.delim)
        keys = [self.store.get(i) for i in order]
        t.add_keys(keys, [TYPES[self.type_codes[i]] for i in order], [self.ttls[i] for i in order])
        return t
