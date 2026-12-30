"""In-memory key trie (S1 spike result, ADR-0001 candidate). Qt-free.

ref >= 0 is a folder id, ref < 0 is a leaf (~ref = key id). Children keep arrival order until
`sorted_copy` rebuilds the tree in lexicographic order.
"""
from __future__ import annotations

import re
from array import array
from dataclasses import dataclass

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


@dataclass(frozen=True)
class TreeStyle:
    """How key names become folders (FR-KEY-005, -030). Display only: the stored names are never changed."""
    separators: tuple[bytes, ...] = (b":",)
    max_level: int = 0               # most folders on top of each other; 0 = unlimited
    last_part_only: bool = True
    flat: bool = False


class MemTree:
    def __init__(self, style: TreeStyle = TreeStyle()):
        self.style = style
        seps = () if style.flat else style.separators
        self._one = seps[0] if len(seps) == 1 else None
        self._many = re.compile(b"|".join(map(re.escape, seps))) if len(seps) > 1 else None
        self.store = KeyStore()
        self.type_codes = array("b")
        self.ttls = array("l")
        self.nodes = [_Node(b"", 0, 0)]
        self.type_count = [0] * len(TYPES)

    def split(self, key: bytes) -> list[bytes]:
        """Folder names, then what is left of the name (which keeps any separators past the fold level)."""
        limit = self.style.max_level
        if self._one:
            return key.split(self._one, limit or -1)
        if self._many:
            return self._many.split(key, limit)      # re: maxsplit 0 = unlimited
        return [key]

    def leaf_name(self, key: bytes) -> bytes:
        """What a key shows under its folder; the whole name if nothing is left after the last separator."""
        if self.style.flat or not self.style.last_part_only:
            return key
        return self.split(key)[-1] or key

    def add_keys(self, keys, types=None, ttls=None, group: bool = False) -> set:
        """`group` puts every key under a root folder named after its type (the real key stays in the store)."""
        dirty = set()
        nodes, store = self.nodes, self.store
        for i, key in enumerate(keys):
            node, fid = nodes[0], 0
            code = _TCODE.get(types[i], 6) if types else 6
            segs = self.split(key)
            if group:
                segs.insert(0, TYPES[code].encode())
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
            self.type_codes.append(code)
            self.type_count[code] += 1
            self.ttls.append(ttls[i] if ttls else -1)
            dirty.add(fid)
        return dirty

    def nchild(self, fid):
        return len(self.nodes[fid].kids)

    def path_of(self, fid: int) -> tuple:
        """Folder names from the root down to folder `fid`."""
        names = []
        while fid:
            n = self.nodes[fid]
            names.append(n.name)
            fid = n.parent
        return tuple(reversed(names))

    def fid_of(self, path: tuple):
        fid = 0
        for s in path:
            look = self.nodes[fid].look
            fid = look.get(s) if look else None
            if fid is None:
                return None
        return fid

    def find(self, key: bytes, group: bool = False):
        """Where `key` sits: (folder ids from the root down, index among the last folder's children), or None."""
        segs = self.split(key)
        for head in ([t.encode() for t in TYPES] if group else [None]):
            path = segs[:-1] if head is None else [head] + segs[:-1]
            fid, chain = 0, []
            for s in path:
                look = self.nodes[fid].look
                nf = look.get(s) if look else None
                if nf is None:
                    break
                chain.append(nf)
                fid = nf
            else:
                for i, ref in enumerate(self.nodes[fid].kids):
                    if ref < 0 and self.store.get(~ref) == key:
                        return chain, i
        return None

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
        t = MemTree(self.style)
        keys = [self.store.get(i) for i in order]
        t.add_keys(keys, [TYPES[self.type_codes[i]] for i in order], [self.ttls[i] for i in order])
        return t

    def rebuilt(self, order: bool, types: frozenset | set, group: bool, style: TreeStyle | None = None) -> "MemTree":
        """A new tree with only the wanted types, optionally grouped under type folders and sorted."""
        tc = self.type_codes
        ids = [i for i in range(self.store.n) if not types or TYPES[tc[i]] in types]
        if order:
            ids.sort(key=(lambda i: (tc[i], self.store.get(i))) if group else self.store.get)
        elif group:
            ids.sort(key=tc.__getitem__)  # stable: keeps scan order inside a group
        t = MemTree(style or self.style)
        for lo in range(0, len(ids), 20_000):
            part = ids[lo:lo + 20_000]
            t.add_keys([self.store.get(i) for i in part], [TYPES[tc[i]] for i in part],
                       [self.ttls[i] for i in part], group)
        return t
