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
