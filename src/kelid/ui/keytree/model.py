"""Flattened virtual tree: a QTableView over a one-column model whose rows are the visible tree rows.

Expansion state lives in the model as ordered segments, so expanding a 100k-child folder is ONE
beginInsertRows with no per-row callbacks (spike S1 result: QTreeView fails this, QTableView passes).
"""
from __future__ import annotations

from bisect import bisect_right

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt

from kelid.domain.decoders import escape_name
from kelid.ui.safe_text import plain_tip

ROLE_ROW = int(Qt.ItemDataRole.UserRole) + 1  # (name, is_folder, aux, type, ttl, depth, expanded, full_key)
_FLAGS = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable


def _disp(b: bytes) -> str:
    return escape_name(b)


def _leaf_name(key: bytes, delim: bytes) -> bytes:
    i = key.rfind(delim) if delim else -1
    return key[i + 1:] if i >= 0 and i + 1 < len(key) else key


class _Seg:
    __slots__ = ("fid", "lo", "hi", "depth", "start")

    def __init__(self, fid, lo, hi, depth):
        self.fid, self.lo, self.hi, self.depth, self.start = fid, lo, hi, depth, 0


class FlatTreeModel(QAbstractItemModel):
    def __init__(self, tree, parent=None):
        super().__init__(parent)
        self.t = tree
        self._reset_state()

    def _reset_state(self):
        self.segs = [_Seg(0, 0, 0, 0)]
        self.expanded: set[int] = set()
        self.announced: dict[int, int] = {}
        self._restart()

    def _restart(self):
        s = 0
        for g in self.segs:
            g.start = s
            s += g.hi - g.lo
        self.total = s
        self.starts = [g.start for g in self.segs]

    def set_tree(self, tree):
        self.beginResetModel()
        self.t = tree
        self._reset_state()
        self.endResetModel()

    # ---- required overrides (flat: no parents)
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

    def row_of(self, fid, cr):
        """The visible row of child `cr` of folder `fid`, or None while that folder is collapsed."""
        for g in self.segs:
            if g.fid == fid and g.lo <= cr < g.hi:
                return g.start + cr - g.lo
        return None

    def ref_at(self, row):
        si, g, cr = self._locate(row)
        return self.t.child(g.fid, cr), g.depth, g.fid, cr

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role not in (ROLE_ROW, Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return None
        si, g, cr = self._locate(index.row())
        ref, name, aux = self.t.child(g.fid, cr)
        d = self.t.delim
        if role == Qt.ItemDataRole.ToolTipRole:
            return plain_tip(_disp(name)) if ref < 0 else None
        if role == Qt.ItemDataRole.DisplayRole:
            return _disp(name) if ref >= 0 else _disp(_leaf_name(name, d))
        if ref >= 0:
            return (_disp(name), True, aux, None, 0, g.depth, ref in self.expanded, None)
        typ, ttl = self.t.meta(~ref)
        return (_disp(_leaf_name(name, d)), False, 0, typ, ttl, g.depth, False, name)

    # ---- expansion
    def is_folder(self, row):
        return self.ref_at(row)[0][0] >= 0

    def toggle(self, row):
        (ref, *_), *_rest = self.ref_at(row)
        if ref < 0:
            return
        self.collapse(row) if ref in self.expanded else self.expand(row)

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
        return n

    def collapse(self, row) -> int:
        (ref, name, aux), depth, pfid, cr = self.ref_at(row)
        if ref < 0 or ref not in self.expanded:
            return 0
        si, g, _ = self._locate(row)
        j = si + 1
        removed = 0
        gone = []
        while j < len(self.segs) and self.segs[j].depth > depth:
            removed += self.segs[j].hi - self.segs[j].lo
            gone.append(self.segs[j])
            j += 1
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

    def publish(self, dirty) -> int:
        """Announce rows added to the tree since the last call (one insert per grown folder)."""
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
            si = max(i for i, g in enumerate(self.segs) if g.fid == fid)  # open-ended last segment
            g = self.segs[si]
            row = g.start + (g.hi - g.lo)
            self.beginInsertRows(QModelIndex(), row, row + new - old - 1)
            g.hi += new - old
            self.announced[fid] = new
            self._restart()
            self.endInsertRows()
            sig += 1
        return sig
