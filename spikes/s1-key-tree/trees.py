"""Tree back-ends for the S1 key-tree spike. No Qt imports here (services stay Qt-free).

Common API consumed by the model (fid = folder id, 0 = root; ref >= 0 folder id,
ref < 0 leaf):
    nchild(fid) -> int                    number of children (rows)
    child(fid, row) -> (ref, name, aux)   aux = descendant count (folder) / full key (leaf)
    parent_of(fid) -> (parent_fid, row)
    path_of(fid) -> tuple[bytes,...]
    find_child_folder(fid, name) -> fid | -1
    add_keys(list[bytes]) -> set[fid]     fids whose child list grew (mutates)
Children are kept in ARRIVAL order (no sort) - see README caveats.
"""
from __future__ import annotations
import os, sqlite3
from array import array

CHUNK = 65536


class KeyStore:
    """Append-only chunked bytes store: one blob + array('I') offsets per 64k keys."""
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
            self._seal()
        return kid

    def _seal(self):
        offs = array("I", [0])
        tot = 0
        for k in self.pending:
            tot += len(k)
            offs.append(tot)
        self.blobs.append(b"".join(self.pending))
        self.offs.append(offs)
        self.pending = []

    def get(self, kid: int) -> bytes:
        c, i = divmod(kid, CHUNK)
        if c == len(self.blobs):
            return self.pending[i]
        o = self.offs[c]
        return self.blobs[c][o[i]:o[i + 1]]


class _Node:
    __slots__ = ("name", "parent", "row", "kids", "look", "cnt")

    def __init__(self, name, parent, row):
        self.name = name; self.parent = parent; self.row = row
        self.kids = array("i"); self.look = None; self.cnt = 0


class MemTree:
    """In-memory trie of folders + KeyStore; leaves are ids into the store."""
    kind = "mem"

    def __init__(self, delims: bytes = b":/"):
        self.delims = delims
        self.tbl = bytes.maketrans(delims, bytes([delims[0]]) * len(delims)) if delims else None
        self.d0 = delims[:1]
        self.store = KeyStore()
        self.nodes = [_Node(b"", 0, 0)]

    def add_keys(self, keys) -> set:
        dirty = set(); nodes = self.nodes; store = self.store
        tbl, d0 = self.tbl, self.d0
        for key in keys:
            node = nodes[0]; fid = 0
            if tbl is not None:
                segs = key.translate(tbl).split(d0)
                for s in segs[:-1]:
                    node.cnt += 1
                    look = node.look
                    if look is None:
                        look = node.look = {}
                    nf = look.get(s)
                    if nf is None:
                        nf = len(nodes)
                        child = _Node(s, fid, len(node.kids))
                        nodes.append(child)
                        node.kids.append(nf)
                        look[s] = nf
                        dirty.add(fid)
                    fid = nf; node = nodes[nf]
            node.cnt += 1
            node.kids.append(~store.add(key))
            dirty.add(fid)
        return dirty

    def nchild(self, fid): return len(self.nodes[fid].kids)

    def child(self, fid, row):
        ref = self.nodes[fid].kids[row]
        if ref >= 0:
            n = self.nodes[ref]
            return ref, n.name, n.cnt
        key = self.store.get(~ref)
        return ref, key, key

    def parent_of(self, fid):
        n = self.nodes[fid]; return n.parent, n.row

    def path_of(self, fid):
        p = []
        while fid:
            n = self.nodes[fid]; p.append(n.name); fid = n.parent
        return tuple(reversed(p))

    def find_child_folder(self, fid, name):
        look = self.nodes[fid].look
        return look.get(name, -1) if look else -1

    def find_leaf_row(self, fid, key):
        kids = self.nodes[fid].kids
        for r in range(len(kids)):
            if kids[r] < 0 and self.store.get(~kids[r]) == key:
                return r
        return -1

    def total_keys(self): return self.store.n
    def close(self): pass


class SqliteTree:
    """Folder/leaf tree in SQLite (temp file DB, WAL). Writer connection is used by the
    ingest thread only; the model reads through a second connection with small caches."""
    kind = "sqlite"
    PAGE = 256

    def __init__(self, path: str, delims: bytes = b":/", cache_kib: int = 65536):
        self.path = path; self.delims = delims
        self.tbl = bytes.maketrans(delims, bytes([delims[0]]) * len(delims)) if delims else None
        self.d0 = delims[:1]
        for ext in ("", "-wal", "-shm"):
            if os.path.exists(path + ext):
                os.remove(path + ext)
        self.w = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.w.execute("PRAGMA journal_mode=WAL"); self.w.execute("PRAGMA synchronous=OFF")
        self.w.execute(f"PRAGMA cache_size=-{cache_kib}")
        self.w.execute("CREATE TABLE nodes(id INTEGER PRIMARY KEY, parent INTEGER NOT NULL, r INTEGER NOT NULL,"
                       " kind INTEGER NOT NULL, name BLOB NOT NULL, n INTEGER NOT NULL DEFAULT 0)")
        self.w.execute("CREATE INDEX nodes_parent_r ON nodes(parent, r)")
        self.w.execute("CREATE UNIQUE INDEX nodes_folder ON nodes(parent, name) WHERE kind=1")
        self.w.execute("INSERT INTO nodes(id,parent,r,kind,name,n) VALUES(0,-1,0,1,x'',0)")
        self.next_id = 1
        self.fcache: dict = {}        # (parent, seg) -> fid  (writer side, bounded)
        self.nch: dict = {0: 0}       # fid -> child count (writer side authoritative, bounded)
        self.cnt: dict = {}           # fid -> descendant count (writer side)
        self.r = sqlite3.connect(path, check_same_thread=False)
        self.r.execute(f"PRAGMA cache_size=-{cache_kib // 4}")
        self.pages: dict = {}         # (fid, page) -> list of rows (reader side, bounded)
        self.rcount: dict = {}        # reader-visible child counts
        self.rcnt: dict = {}

    # ---- writer (ingest thread) ----
    def _nch(self, fid):
        v = self.nch.get(fid)
        if v is None:
            v = self.w.execute("SELECT count(*) FROM nodes WHERE parent=?", (fid,)).fetchone()[0]
            self.nch[fid] = v
        return v

    def add_keys(self, keys) -> dict:
        """Returns {fid: new child count} for folders that grew."""
        w = self.w; tbl, d0 = self.tbl, self.d0
        grown = {}; ins = []; cntinc: dict = {}
        w.execute("BEGIN")
        fcache = self.fcache; nch = self.nch
        for key in keys:
            fid = 0
            if tbl is not None:
                segs = key.translate(tbl).split(d0)
                for s in segs[:-1]:
                    cntinc[fid] = cntinc.get(fid, 0) + 1
                    k = (fid, s)
                    nf = fcache.get(k)
                    if nf is None:
                        row = w.execute("SELECT id FROM nodes WHERE parent=? AND name=? AND kind=1", (fid, s)).fetchone()
                        if row:
                            nf = row[0]
                        else:
                            nf = self.next_id; self.next_id += 1
                            r = self._nch(fid)
                            w.execute("INSERT INTO nodes(id,parent,r,kind,name) VALUES(?,?,?,1,?)", (nf, fid, r, s))
                            nch[fid] = r + 1; nch[nf] = 0
                            grown[fid] = r + 1
                        if len(fcache) > 400_000:
                            fcache.clear()
                        fcache[k] = nf
                    fid = nf
            cntinc[fid] = cntinc.get(fid, 0) + 1
            r = self._nch(fid)
            nid = self.next_id; self.next_id += 1
            ins.append((nid, fid, r, key))
            nch[fid] = r + 1; grown[fid] = r + 1
        w.executemany("INSERT INTO nodes(id,parent,r,kind,name) VALUES(?,?,?,0,?)",
                      [(a, b, c, d) for a, b, c, d in ins])
        w.executemany("UPDATE nodes SET n=n+? WHERE id=?", [(v, k) for k, v in cntinc.items()])
        w.execute("COMMIT")
        if len(nch) > 600_000:   # bound writer memory; counts are re-read lazily
            keep = {k: v for k, v in nch.items() if k in grown}
            nch.clear(); nch.update(keep)
        return grown

    # ---- reader (UI thread) ----
    def invalidate(self, fids):
        for f in fids:
            self.rcount.pop(f, None); self.rcnt.pop(f, None)
        if self.pages:
            dead = [k for k in self.pages if k[0] in fids]
            for k in dead:
                del self.pages[k]

    def nchild(self, fid):
        v = self.rcount.get(fid)
        if v is None:
            v = self.r.execute("SELECT count(*) FROM nodes WHERE parent=?", (fid,)).fetchone()[0]
            if len(self.rcount) > 200_000:
                self.rcount.clear()
            self.rcount[fid] = v
        return v

    def child(self, fid, row):
        pg = row // self.PAGE
        rows = self.pages.get((fid, pg))
        if rows is None:
            rows = self.r.execute("SELECT id,kind,name,n FROM nodes WHERE parent=? AND r>=? AND r<? ORDER BY r",
                                  (fid, pg * self.PAGE, (pg + 1) * self.PAGE)).fetchall()
            if len(self.pages) > 400:
                self.pages.clear()
            self.pages[(fid, pg)] = rows
        nid, kind, name, n = rows[row - pg * self.PAGE]
        return (nid, name, n) if kind == 1 else (-nid, name, name)

    def parent_of(self, fid):
        return self.r.execute("SELECT parent,r FROM nodes WHERE id=?", (fid,)).fetchone()

    def path_of(self, fid):
        p = []
        while fid:
            par, name = self.r.execute("SELECT parent,name FROM nodes WHERE id=?", (fid,)).fetchone()
            p.append(name); fid = par
        return tuple(reversed(p))

    def find_child_folder(self, fid, name):
        row = self.r.execute("SELECT id FROM nodes WHERE parent=? AND name=? AND kind=1", (fid, name)).fetchone()
        return row[0] if row else -1

    def find_leaf_row(self, fid, key):
        row = self.r.execute("SELECT r FROM nodes WHERE parent=? AND name=? AND kind=0", (fid, key)).fetchone()
        return row[0] if row else -1

    def total_keys(self):
        return self.r.execute("SELECT count(*) FROM nodes WHERE kind=0").fetchone()[0]

    def close(self):
        for c in (self.r, self.w):
            try: c.close()
            except Exception: pass
        for ext in ("", "-wal", "-shm"):
            try: os.remove(self.path + ext)
            except OSError: pass
