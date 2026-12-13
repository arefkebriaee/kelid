"""Key tree widget: QTableView + FlatTreeModel. Pure view: it holds the tree data it displays."""
from __future__ import annotations

from PySide6.QtCore import QModelIndex, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView

from kelid.ui.keytree.delegate import RowDelegate
from kelid.ui.keytree.model import ROLE_ROW, FlatTreeModel
from kelid.ui.keytree.tree import TYPES, MemTree

SORT_LIMIT = 300_000  # rebuild in sorted order only up to this many keys (blocks the UI briefly)


class KeyTreeWidget(QTableView):
    key_selected = Signal(bytes, str, int)  # full key, type, ttl
    folder_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._src = self._tree = MemTree()
        self._sort, self._types = "alpha", set()
        self._model = FlatTreeModel(self._tree, self)
        self._dirty: set[int] = set()
        self._silent = False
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
        self._src = self._tree = MemTree()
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

    def select_key(self, key: bytes) -> tuple[str, int] | None:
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
            self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
        finally:
            self._silent = False
        return tree.meta(~tree.nodes[fid].kids[idx])

    # ---- internals
    def _publish(self) -> None:
        d, self._dirty = self._dirty, set()
        self._model.publish(d)

    def _on_clicked(self, idx: QModelIndex) -> None:
        if self._model.is_folder(idx.row()):
            self._model.toggle(idx.row())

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
