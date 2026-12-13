from PySide6.QtCore import Qt

from kelid.ui.keytree.tree import MemTree


def _tree():
    t = MemTree()
    t.add_keys([b"z", b"a:1", b"b:2", b"c"], ["string", "hash", "list", "hash"], [-1, 5, 6, 7])
    return t


def _top(t):
    return [(t.child(0, i)[1], t.child(0, i)[2]) for i in range(t.nchild(0))]


def test_type_counts_and_filtered_rebuild():
    t = _tree()
    assert t.type_count[:3] == [1, 2, 1]
    r = t.rebuilt(True, {"hash"}, False)
    assert r.total_keys() == 2 and [n for n, _ in _top(r)] == [b"a", b"c"]


def test_group_by_type_makes_type_folders_with_counts_and_real_keys():
    r = _tree().rebuilt(True, set(), True)
    assert _top(r) == [(b"string", 1), (b"hash", 2), (b"list", 1)]
    assert sorted(r.all_keys()) == [b"a:1", b"b:2", b"c", b"z"]      # the store keeps the real keys


def test_unordered_rebuild_keeps_scan_order_within_group():
    r = _tree().rebuilt(False, set(), True)
    assert [n for n, _ in _top(r)] == [b"string", b"hash", b"list"]


def _widget(keys, types=None):
    from PySide6.QtWidgets import QApplication
    from kelid.ui.keytree.widget import KeyTreeWidget
    QApplication.instance() or QApplication([])
    w = KeyTreeWidget()
    w.add_keys(keys, types or ["string"] * len(keys), [-1] * len(keys))
    w.finish("alpha", [])
    return w


def test_select_key_opens_folders_and_selects_silently():
    keys = [b"a:b:c", b"a:b:d", b"a:x", b"top", b"z:1"]
    w = _widget(keys)
    heard = []
    w.key_selected.connect(lambda *a: heard.append(a))
    assert w.select_key(b"a:b:d") == ("string", -1)
    assert w.currentIndex().data(Qt.ItemDataRole.DisplayRole) == "d" and heard == []
    assert w.select_key(b"top") == ("string", -1)
    assert w.select_key(b"missing") is None and w.select_key(b"a:b") is None


def test_select_key_in_type_grouped_view():
    keys = [b"h:1", b"s:1", b"s:2"]
    w = _widget(keys, ["hash", "string", "string"])
    w.apply_view("type", [], True)
    assert w.select_key(b"s:2") == ("string", -1)
    assert w.select_key(b"h:1") == ("hash", -1)
