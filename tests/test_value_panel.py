from concurrent.futures import Future

from kelid.domain.paging import Page
from kelid.services.session import CHUNK, MAX_STRING_VIEW, Session, ValueHead
from kelid.ui.value_panel_presenter import ValuePanelPresenter


class Sess:
    """Futures are resolved by the test, in issue order."""
    def __init__(self): self.pending = []; self.log = []
    def _f(self, *a): self.log.append(a); f = Future(); self.pending.append(f); return f
    def open_value(self, key): return self._f("open", key)
    def get_range(self, key, start, n): return self._f("range", key, start, n)
    def read_page(self, key, typ, cursor, count, seen=None): return self._f("page", key, typ, cursor)
    def ok(self, v): self.pending.pop(0).set_result(v)
    def fail(self, e): self.pending.pop(0).set_exception(e)


class Panel:
    def __init__(self): self.calls = []
    def __getattr__(self, n):
        def f(*a): self.calls.append((n, a))
        return f
    def last(self, name): return [a for c, a in self.calls if c == name][-1]
    def names(self): return [c for c, _ in self.calls]


def immediate(fut, cb): fut.add_done_callback(lambda f: cb(f.exception() or f.result()))


def mk():
    s, v = Sess(), Panel()
    return ValuePanelPresenter(v, s, immediate), v, s


def test_string_text_then_modes_are_local():
    p, v, s = mk()
    p.open(b"k"); assert v.names() == ["show_loading"]
    s.ok(ValueHead(b"k", "string", 60, 9)); assert s.log[-1] == ("range", b"k", 0, 9)
    s.ok("سلام".encode()[:8] + b"!")
    assert v.last("show_text")[0] == "سلام!" and v.last("set_controls")[1] == "text"
    n = len(s.log)
    p.on_mode_changed("hex"); assert v.last("show_text")[0].startswith("00000000:")
    p.on_encoding_changed("windows-1256"); p.on_invisible_toggled(True)
    assert len(s.log) == n                                   # mode/encoding/invisibles never fetch


def test_binary_string_defaults_to_hex_and_badge():
    p, v, s = mk(); p.open(b"k")
    s.ok(ValueHead(b"k", "string", -1, 3)); s.ok(b"\x00\xff\x10")
    assert v.last("set_controls")[1] == "hex" and "Binary" in v.last("set_footer")[1]
    p.on_mode_changed("raw"); assert "\\xff" in v.last("show_text")[0]


def test_large_string_loads_chunks_up_to_cap():
    p, v, s = mk(); size = MAX_STRING_VIEW + 5
    p.open(b"k"); s.ok(ValueHead(b"k", "string", -1, size))
    assert s.log[-1] == ("range", b"k", 0, CHUNK)
    s.ok(b"a" * CHUNK)
    assert v.last("set_footer")[2].startswith("Load next") and v.last("set_banner")[0]
    p.on_load_more(); p.on_load_more()                       # second click ignored while loading
    assert [e for e in s.log if e[0] == "range"] == [("range", b"k", 0, CHUNK), ("range", b"k", CHUNK, CHUNK)]
    s.ok(b"a" * CHUNK)
    for _ in range(MAX_STRING_VIEW // CHUNK - 2):
        p.on_load_more(); s.ok(b"a" * CHUNK)
    assert v.last("set_footer")[2] == "" and "limit" in v.last("set_footer")[0]
    p.on_load_more(); assert not s.pending


def test_empty_string():
    p, v, s = mk(); p.open(b"k"); s.ok(ValueHead(b"k", "string", -1, 0))
    assert v.last("show_text")[0] == "" and not s.pending


def test_hash_pages_with_total_and_more():
    p, v, s = mk(); p.open(b"h"); s.ok(ValueHead(b"h", "hash", -1, 1000))
    assert s.log[-1] == ("page", b"h", "hash", 0)
    s.ok(Page([[b"f", b"v"], [b"g", b"\xff"]], 17, 1000))
    cols, rows, append = v.last("show_table")
    assert cols == ["field", "value"] and rows[1] == ["g", "\\xff"] and not append
    left, badges, more = v.last("set_footer")
    assert left == "Showing 2 of 1,000" and more and "Order not guaranteed" in badges
    p.on_load_more(); assert s.log[-1] == ("page", b"h", "hash", 17)
    s.ok(Page([[b"z", b"1"]], None, 1000))
    assert v.last("show_table")[2] is True and v.last("set_footer")[2] == ""


def test_zset_and_list_columns():
    for typ, cols in (("zset", ["member", "score"]), ("list", ["index", "value"]), ("set", ["member"])):
        p, v, s = mk(); p.open(b"x"); s.ok(ValueHead(b"x", typ, -1, 1)); s.ok(Page([[b"a", b"1e+308"][:len(cols)]], None, 1))
        assert v.last("show_table")[0] == cols


def test_missing_other_and_errors():
    p, v, s = mk(); p.open(b"k"); s.ok(ValueHead(b"k", "none", -2, 0, "none"))
    assert "no longer exists" in v.last("show_message")[0]
    p.open(b"m"); s.ok(ValueHead(b"m", "other", -1, 0, "ReJSON-RL"))
    assert "ReJSON-RL" in v.last("show_message")[1]
    p.open(b"k"); s.fail(ConnectionError("Error 111 connecting")); assert v.last("show_message")[2] is True
    p.open(b"k"); s.fail(RuntimeError("NOPERM this user has no permissions")); assert v.last("show_message")[2] is False


def test_stale_results_are_dropped():
    p, v, s = mk(); p.open(b"a"); p.open(b"b")
    s.ok(ValueHead(b"a", "string", -1, 1)); assert len(s.log) == 2          # a's head is ignored: no range for a
    s.ok(ValueHead(b"b", "string", -1, 1)); s.ok(b"B")
    assert v.last("show_text")[0] == "B"
    p.open(b"c"); p.clear(); s.ok(ValueHead(b"c", "string", -1, 1)); assert v.calls[-1][0] == "show_hint"


def test_wrongtype_reopens_once():
    p, v, s = mk(); p.open(b"k"); s.ok(ValueHead(b"k", "hash", -1, 5))
    s.fail(RuntimeError("WRONGTYPE Operation against a key holding the wrong kind of value"))
    assert s.log[-1] == ("open", b"k")
    s.ok(ValueHead(b"k", "list", -1, 5)); s.fail(RuntimeError("WRONGTYPE again"))
    assert v.last("show_message")[2] is True                                  # second time: an error, no loop


def test_copy_formats_and_close():
    p, v, s = mk(); p.open(b"k"); s.ok(ValueHead(b"k", "string", -1, 3)); s.ok(b"a\xffb")
    p.on_copy("hex"); assert v.last("set_clipboard") == ("61 ff 62",)
    p.on_copy("escaped"); assert v.last("set_clipboard") == ("a\\xffb",)
    p.on_copy("raw"); assert v.last("set_clipboard") == ("a\\xffb",)         # not UTF-8: text clipboard gets escapes
    p.on_copy("key"); assert v.last("set_clipboard") == ("k",)
    p.close(); n = len(v.calls); p.on_mode_changed("raw"); assert len(v.calls) == n
