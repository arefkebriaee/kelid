"""Key tree widget: QTableView + FlatTreeModel. Pure view: it holds the tree data it displays."""
from __future__ import annotations

from PySide6.QtCore import QModelIndex, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView

from kelid.ui.keytree.delegate import RowDelegate
from kelid.ui.keytree.model import ROLE_ROW, FlatTreeModel
from kelid.ui.keytree.tree import TYPES, MemTree, TreeStyle

DIFF_LIMIT = 300_000   # compare old and new key sets only up to this many keys
SORT_LIMIT = 300_000  # rebuild in sorted order only up to this many keys (blocks the UI briefly)


class KeyTreeWidget(QTableView):
    key_selected = Signal(bytes, str, int)  # full key, type, ttl
    key_reclicked = Signal(bytes)           # the already selected key was clicked again
    folder_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._style = TreeStyle()
        self._src = self._tree = MemTree(self._style)
        self._sort, self._types = "alpha", set()
        self._model = FlatTreeModel(self._tree, self)
        self._dirty: set[int] = set()
        self._silent = False
        self._stage: MemTree | None = None     # a refresh scan builds here while the old tree stays on screen
        self._press_same = False
        self.setModel(self._model)
        self.setItemDelegate(RowDelegate(self))
        self.horizontalHeader().hide()
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(RowDelegate.ROW_H)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.setShowGrid(False)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setFrameShape(QTableView.Shape.NoFrame)
        self.setMouseTracking(True)
        self._pub = QTimer(self)
        self._pub.setSingleShot(True)
        self._pub.setInterval(100)
        self._pub.timeout.connect(self._publish)
        self.clicked.connect(self._on_clicked)
        self.selectionModel().currentChanged.connect(lambda cur, _p: self._announce(cur))

    # ---- API used by the browser view
    def clear_keys(self) -> None:
        self._src = self._tree = MemTree(self._style)
        self._dirty.clear()
        self._model.set_tree(self._tree)

    def add_keys(self, keys, types, ttls) -> None:
        if self._tree is self._src:
            self._dirty |= self._src.add_keys(keys, types, ttls)
        else:
            self._src.add_keys(keys, types, ttls)
            want = [i for i, t in enumerate(types) if not self._types or t in self._types]
            self._dirty |= self._tree.add_keys([keys[i] for i in want], [types[i] for i in want],
                                               [ttls[i] for i in want], self._sort == "type")
        if not self._pub.isActive():
            self._pub.start()

    def set_style(self, style: TreeStyle, order: bool) -> None:
        """Regroup the loaded keys under the new folder rules; no rescan."""
        if style == self._style:
            return
        self._style = style
        self._pub.stop()
        self._src = self._src.rebuilt(False, set(), False, style)
        if self._stage is not None:
            self._stage = self._stage.rebuilt(False, set(), False, style)
        self.apply_view(self._sort, self._types, order)

    # ---- refresh: build the new tree off screen, swap it in one step -----------------
    def begin_staging(self) -> None:
        self._stage = MemTree(self._style)

    def stage_keys(self, keys, types, ttls) -> None:
        if self._stage is not None:
            self._stage.add_keys(keys, types, ttls)

    def discard_staging(self) -> None:
        self._stage = None

    def commit_staging(self, sort: str, types):
        """Swap the staged tree in. Keeps expanded folders and the scroll position (by path, not row number).

        Returns (sorted, (added, removed) or None when the lists are too big to compare).
        """
        stage, self._stage = self._stage, None
        if stage is None:
            return self.finish(sort, types), None
        self._pub.stop()
        self._publish()
        old_tree, model, sb = self._tree, self._model, self.verticalScrollBar()
        diff = None
        if self._src.total_keys() <= DIFF_LIMIT and stage.total_keys() <= DIFF_LIMIT:
            before, after = set(self._src.all_keys()), set(stage.all_keys())
            diff = (len(after - before), len(before - after))
        expanded = sorted((old_tree.path_of(f) for f in model.expanded), key=len)
        anchor, offset, old_value = None, 0, sb.value()
        row0 = self.rowAt(0)
        if row0 >= 0:
            (ref, name, _aux), _d, _pf, _cr = model.ref_at(row0)
            anchor = ("f", old_tree.path_of(ref)) if ref >= 0 else ("k", name)
            offset = old_value - row0 * RowDelegate.ROW_H
        self.setUpdatesEnabled(False)
        try:
            self._src = stage
            ordered = self.apply_view(sort, types, True)
            tree = self._tree
            for path in expanded:
                fid = tree.fid_of(path)
                if fid:
                    row = model.row_of(tree.nodes[fid].parent, tree.nodes[fid].row)
                    if row is not None:
                        model.expand(row)
            self.doItemsLayout()                    # the scroll range must be current before it is set
            row = self._row_of_anchor(anchor, sort) if anchor else None
            sb.setValue(old_value if row is None else row * RowDelegate.ROW_H + offset)
        finally:
            self.setUpdatesEnabled(True)
        return ordered, diff

    def _row_of_anchor(self, anchor, sort):
        tree, model = self._tree, self._model
        kind, ident = anchor
        if kind == "f":
            fid = tree.fid_of(ident)
            return model.row_of(tree.nodes[fid].parent, tree.nodes[fid].row) if fid else None
        found = tree.find(ident, sort == "type")
        if not found:
            return None
        chain, idx = found
        return model.row_of(chain[-1] if chain else 0, idx)

    def apply_view(self, sort: str, types, order: bool) -> bool:
        """Rebuild the shown tree from the loaded keys: sort mode, type filter, optional ordering.

        Returns True if the shown keys are sorted (only up to SORT_LIMIT keys; blocks the UI briefly).
        """
        self._pub.stop()
        self._sort, self._types = sort, set(types)
        ordered = order and self._src.total_keys() <= SORT_LIMIT
        if sort == "alpha" and not self._types and not ordered:
            self._tree = self._src
        else:
            self._tree = self._src.rebuilt(ordered, self._types, sort == "type")
        self._dirty.clear()
        self._model.set_tree(self._tree)
        self._model.publish({0})
        return ordered

    def finish(self, sort: str, types) -> bool:
        self._publish()
        return self.apply_view(sort, types, True)

    def type_counts(self) -> dict:
        return dict(zip(TYPES, self._src.type_count))

    def total_keys(self) -> int:
        return self._tree.total_keys()

    def select_key(self, key: bytes, scroll: bool = True) -> tuple[str, int] | None:
        """Highlight `key` (opening its folders) without announcing it. Returns (type, ttl), or None if not shown."""
        tree, model = self._tree, self._model
        found = tree.find(key, self._sort == "type")
        if not found:
            return None
        chain, idx = found
        fid = 0
        for nf in chain:
            row = model.row_of(fid, tree.nodes[nf].row)
            if row is None:
                return None
            model.expand(row)
            fid = nf
        row = model.row_of(fid, idx)
        if row is None:
            return None
        self._silent = True
        try:
            index = model.index(row)
            self.setCurrentIndex(index)
            if scroll:
                self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
        finally:
            self._silent = False
        return tree.meta(~tree.nodes[fid].kids[idx])

    # ---- internals
    def _publish(self) -> None:
        d, self._dirty = self._dirty, set()
        self._model.publish(d)

    def mousePressEvent(self, e) -> None:
        idx = self.indexAt(e.position().toPoint())
        self._press_same = idx.isValid() and idx == self.currentIndex()
        super().mousePressEvent(e)

    def _on_clicked(self, idx: QModelIndex) -> None:
        if self._model.is_folder(idx.row()):
            self._model.toggle(idx.row())
        elif self._press_same:
            self.key_reclicked.emit(idx.data(ROLE_ROW)[7])

    def _announce(self, idx: QModelIndex) -> None:
        if self._silent or not idx.isValid():
            return
        name, is_folder, _c, typ, ttl, _d, _e, full = idx.data(ROLE_ROW)
        if is_folder:
            self.folder_selected.emit(name)
        else:
            self.key_selected.emit(full, typ, ttl)

    def keyPressEvent(self, e) -> None:
        idx = self.currentIndex()
        if idx.isValid():
            k = e.key()
            if k == Qt.Key.Key_Right and self._model.is_folder(idx.row()):
                if not self._model.expand(idx.row()):
                    self.setCurrentIndex(self._model.index(idx.row() + 1))
                return
            if k == Qt.Key.Key_Left and self._model.is_folder(idx.row()):
                self._model.collapse(idx.row())
                return
            if k == Qt.Key.Key_C and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
                row = idx.data(ROLE_ROW)
                text = row[7].decode("utf-8", "backslashreplace") if row[7] else row[0]
                QGuiApplication.clipboard().setText(text)
                return
        if idx.isValid() and e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._on_clicked(idx)
            return
        super().keyPressEvent(e)
