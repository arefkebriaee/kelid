"""Lazy QAbstractItemModel over a trees.* back-end (no widget classes: could back QML)."""
from __future__ import annotations
from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt, QObject

ROLE_ROW = int(Qt.ItemDataRole.UserRole) + 1   # one call returns everything the delegate paints
TYPES = ("string", "hash", "list", "set", "zset", "stream")


def _tag(kid: int):
    """Deterministic fake TYPE and TTL for the synthetic design-system row."""
    t = TYPES[kid % 6 if kid % 7 else 0]
    ttl = -1 if kid % 3 == 0 else (kid * 7919) % 86400
    return t, ttl


class KeyTreeModel(QAbstractItemModel):
    def __init__(self, tree, parent: QObject | None = None):
        super().__init__(parent)
        self.t = tree
        self.announced: dict[int, int] = {}   # fid -> row count the view has been told about

    # ---- helpers ----
    def _fid(self, idx: QModelIndex) -> int:
        if not idx.isValid():
            return 0
        return self.t.child(idx.internalId(), idx.row())[0]

    def _count(self, fid: int) -> int:
        n = self.announced.get(fid)
        if n is None:
            n = self.t.nchild(fid)
            self.announced[fid] = n
        return n

    def index_for_fid(self, fid: int) -> QModelIndex:
        if fid == 0:
            return QModelIndex()
        par, row = self.t.parent_of(fid)
        return self.createIndex(row, 0, par)

    # ---- QAbstractItemModel ----
    def index(self, row, column, parent=QModelIndex()):
        if column != 0 or row < 0:
            return QModelIndex()
        fid = self._fid(parent)
        if fid < 0 or row >= self._count(fid):
            return QModelIndex()
        return self.createIndex(row, 0, fid)

    def parent(self, index):
        if not index.isValid():
            return QModelIndex()
        fid = index.internalId()
        if fid == 0:
            return QModelIndex()
        par, row = self.t.parent_of(fid)
        return self.createIndex(row, 0, par)

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid() and parent.column() != 0:
            return 0
        fid = self._fid(parent)
        return 0 if fid < 0 else self._count(fid)

    def hasChildren(self, parent=QModelIndex()):
        fid = self._fid(parent)
        if fid < 0:
            return False
        n = self.announced.get(fid)
        return (n if n is not None else self.t.nchild(fid)) > 0

    def columnCount(self, parent=QModelIndex()):
        return 1

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            ref, name, aux = self.t.child(index.internalId(), index.row())
            return _disp(name)
        if role == ROLE_ROW:
            ref, name, aux = self.t.child(index.internalId(), index.row())
            if ref >= 0:
                return (_disp(name), True, aux, None, 0)
            t, ttl = _tag(~ref if self.t.kind == "mem" else -ref)
            return (_disp(_leaf_name(name)), False, 0, t, ttl)
        return None

    def flags(self, index):
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    # ---- incremental ingest notifications (UI thread) ----
    def publish(self, dirty) -> int:
        """Announce growth of already-seen folders. Returns number of insert signals."""
        sig = 0
        for fid in list(dirty):
            old = self.announced.get(fid)
            if old is None:
                continue
            new = self.t.nchild(fid)
            if new > old:
                p = self.index_for_fid(fid)
                self.beginInsertRows(p, old, new - 1)
                self.announced[fid] = new
                self.endInsertRows()
                sig += 1
        return sig

    def path_to_index(self, path: tuple) -> QModelIndex:
        fid = 0
        for seg in path:
            fid = self.t.find_child_folder(fid, seg)
            if fid < 0:
                return QModelIndex()
        return self.index_for_fid(fid)

    def leaf_index(self, parent_path: tuple, key: bytes) -> QModelIndex:
        p = self.path_to_index(parent_path)
        fid = self._fid(p)
        row = self.t.find_leaf_row(fid, key)
        return self.index(row, 0, p) if row >= 0 else QModelIndex()


def _disp(b: bytes) -> str:
    return b.decode("utf-8", "backslashreplace")


def _leaf_name(key: bytes) -> bytes:
    i = max(key.rfind(b":"), key.rfind(b"/"))
    return key[i + 1:] if i >= 0 and i + 1 < len(key) else key


# ======================================================================================
# V3: flattened virtual tree.  QTableView (O(1) layout, only visible rows are queried) over
# a one-column model whose rows are the *currently visible* tree rows.  Expansion state lives
# in the model as ordered "segments" (runs of consecutive child rows of one folder), so
# expanding a 100k-child folder is ONE beginInsertRows(100k) with no per-row callbacks.
# ======================================================================================
from bisect import bisect_right
from PySide6.QtCore import QAbstractTableModel

ROLE_FLAT = ROLE_ROW   # tuple: (name, is_folder, aux, type, ttl, depth, expanded)


class _Seg:
    __slots__ = ("fid", "lo", "hi", "depth", "start")

    def __init__(self, fid, lo, hi, depth):
        self.fid = fid; self.lo = lo; self.hi = hi; self.depth = depth; self.start = 0


class FlatTreeModel(QAbstractItemModel):
    def __init__(self, tree, parent=None):
        super().__init__(parent)
        self.t = tree
        self.expanded: set[int] = set()
        self.announced: dict[int, int] = {}
        self._reset_state()

    def _reset_state(self):
        self.segs = [_Seg(0, 0, 0, 0)]
        self.expanded = set(); self.announced = {}
        self._restart()

    def _restart(self):
        s = 0
        for g in self.segs:
            g.start = s; s += g.hi - g.lo
        self.total = s
        self.starts = [g.start for g in self.segs]

    def set_tree(self, tree):
        self.beginResetModel(); self.t = tree; self._reset_state(); self.endResetModel()

    # --- required overrides (flat: no parents) ---
    def index(self, row, column=0, parent=QModelIndex()):
        if parent.isValid() or column != 0 or not (0 <= row < self.total):
            return QModelIndex()
        return self.createIndex(row, 0, 0)

    def parent(self, index=None):
        return QModelIndex()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.total

    def columnCount(self, parent=QModelIndex()):
        return 1

    def flags(self, index):
        return _FLAGS

    def _locate(self, row):
        si = bisect_right(self.starts, row) - 1
        g = self.segs[si]
        return si, g, g.lo + row - g.start

    def ref_at(self, row):
        si, g, cr = self._locate(row)
        return self.t.child(g.fid, cr), g.depth, g.fid, cr

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role == ROLE_FLAT or role == Qt.ItemDataRole.DisplayRole:
            si, g, cr = self._locate(index.row())
            ref, name, aux = self.t.child(g.fid, cr)
            if role == Qt.ItemDataRole.DisplayRole:
                return _disp(name) if ref >= 0 else _disp(_leaf_name(name))
            if ref >= 0:
                return (_disp(name), True, aux, None, 0, g.depth, ref in self.expanded)
            t, ttl = _tag(~ref if self.t.kind == "mem" else -ref)
            return (_disp(_leaf_name(name)), False, 0, t, ttl, g.depth, False)
        return None

    # --- expansion ---
    def is_folder(self, row):
        return self.ref_at(row)[0][0] >= 0

    def is_expanded_row(self, row):
        ref = self.ref_at(row)[0][0]
        return ref >= 0 and ref in self.expanded

    def expand(self, row) -> int:
        (ref, name, aux), depth, pfid, cr = self.ref_at(row)
        if ref < 0 or ref in self.expanded:
            return 0
        n = self.announced.get(ref)
        if n is None:
            n = self.announced[ref] = self.t.nchild(ref)
        self.expanded.add(ref)
        si, g, _ = self._locate(row)
        new = [_Seg(ref, 0, n, depth + 1)]
        if n:
            self.beginInsertRows(QModelIndex(), row + 1, row + n)
        tail = _Seg(g.fid, cr + 1, g.hi, g.depth) if cr + 1 < g.hi else None
        g.hi = cr + 1
        self.segs[si + 1:si + 1] = new + ([tail] if tail else [])
        self._restart()
        if n:
            self.endInsertRows()
        # keep the "last segment of fid" growth rule valid: tail now holds the open end
        return n

    def collapse(self, row) -> int:
        (ref, name, aux), depth, pfid, cr = self.ref_at(row)
        if ref < 0 or ref not in self.expanded:
            return 0
        si, g, _ = self._locate(row)
        # segments of the folder and its expanded descendants follow directly (depth > folder depth)
        j = si + 1; removed = 0; gone = []
        while j < len(self.segs) and self.segs[j].depth > depth:
            removed += self.segs[j].hi - self.segs[j].lo; gone.append(self.segs[j]); j += 1
        if removed:
            self.beginRemoveRows(QModelIndex(), row + 1, row + removed)
        for s in gone:
            self.expanded.discard(s.fid)
        self.expanded.discard(ref)
        del self.segs[si + 1:j]
        self._restart()
        if removed:
            self.endRemoveRows()
        return removed

    def row_of_fid(self, fid) -> int:
        """visible row of a folder, -1 if hidden (some ancestor collapsed)"""
        if fid == 0:
            return -1
        par, r = self.t.parent_of(fid)
        for g in self.segs:
            if g.fid == par and g.lo <= r < g.hi:
                return g.start + r - g.lo
        return -1

    def expand_path(self, path) -> bool:
        fid = 0
        for seg in path:
            fid = self.t.find_child_folder(fid, seg)
            if fid < 0:
                return False
            r = self.row_of_fid(fid)
            if r < 0:
                return False
            self.expand(r)
        return True

    def collapse_path(self, path):
        fid = 0
        for seg in path:
            fid = self.t.find_child_folder(fid, seg)
        r = self.row_of_fid(fid)
        if r >= 0:
            self.collapse(r)

    def expanded_paths(self):
        return {self.t.path_of(f) for f in self.expanded}

    def collapse_all(self):
        if self.total != self.announced.get(0, self.total) or len(self.segs) > 1:
            self.beginResetModel()
            n = self.t.nchild(0); self.announced = {0: n}
            self.segs = [_Seg(0, 0, n, 0)]; self.expanded = set(); self._restart()
            self.endResetModel()

    def find_row(self, parent_path, key) -> int:
        """visible row of leaf `key` under an expanded folder path, -1 otherwise"""
        fid = 0
        for seg in parent_path:
            fid = self.t.find_child_folder(fid, seg)
            if fid < 0:
                return -1
        lr = self.t.find_leaf_row(fid, key)
        if lr < 0:
            return -1
        for g in self.segs:
            if g.fid == fid and g.lo <= lr < g.hi:
                return g.start + lr - g.lo
        return -1

    def publish(self, dirty) -> int:
        sig = 0
        for fid in list(dirty):
            if fid == 0 and 0 not in self.announced:
                self.announced[0] = 0
            old = self.announced.get(fid)
            if old is None:
                continue
            new = self.t.nchild(fid)
            if new <= old:
                continue
            si = max(i for i, g in enumerate(self.segs) if g.fid == fid)   # open-ended last segment
            g = self.segs[si]
            row = g.start + (g.hi - g.lo)
            self.beginInsertRows(QModelIndex(), row, row + new - old - 1)
            g.hi += new - old
            self.announced[fid] = new
            self._restart()
            self.endInsertRows()
            sig += 1
        return sig


_FLAGS = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
