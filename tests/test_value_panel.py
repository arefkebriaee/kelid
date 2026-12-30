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
    p.open(b"k"); assert v.names()[-1] == "show_loading"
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
    p, v, s = mk(); p.set_options(2, False, True); p.open(b"h"); s.ok(ValueHead(b"h", "hash", -1, 1000))
    assert s.log[-1] == ("page", b"h", "hash", 0)
    s.ok(Page([[b"f", b"v"], [b"g", b"\xff"]], 17, 1000))
    cols, rows, append = v.last("show_table")
    assert cols == ["field", "value"] and rows[1] == ["g", "\\xff"] and not append
    left, badges, more = v.last("set_footer")
    assert left == "Rows 1–2 of 1,000" and more == "Next 2" and "Order not guaranteed" in badges
    p.on_load_more(); assert s.log[-1] == ("page", b"h", "hash", 17)
    s.ok(Page([[b"z", b"1"]], None, 1000))
    assert v.last("set_footer")[2] == "" and v.last("set_pager") == (True,)
    assert v.last("show_table")[1] == [["z", "1"]] and v.last("set_footer")[0] == "Rows 3–3 of 1,000"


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


def hash_panel(pages):
    """A hash with the given pages already requested one by one; returns (presenter, view, session)."""
    p, v, s = mk()
    p.set_options(len(pages[0].rows), False, True)        # one reply fills one page, as with a real server
    p.open(b"h"); s.ok(ValueHead(b"h", "hash", -1, 99))
    s.ok(pages[0])
    for pg in pages[1:]:
        p.on_load_more(); s.ok(pg)
    return p, v, s


def test_prev_and_next_use_the_cache_without_io():
    p, v, s = hash_panel([Page([[b"a", b"1"], [b"b", b"2"]], 7, 99), Page([[b"c", b"3"]], 9, 99)])
    assert v.last("show_table")[1] == [["c", "3"]]
    n = len(s.log)
    p.on_prev_page(); assert v.last("show_table")[1] == [["a", "1"], ["b", "2"]] and v.last("set_pager") == (False,)
    assert v.last("set_footer")[2] == "Next 2"             # page 2 is cached
    p.on_load_more(); assert v.last("show_table")[1] == [["c", "3"]]
    p.on_prev_page(); p.on_prev_page()                      # already at the first page: ignored
    assert len(s.log) == n                                  # never re-reads (SCAN order is not stable)


def test_next_past_the_loaded_pages_fetches_once():
    p, v, s = hash_panel([Page([[b"a", b"1"]], 7, 99)])
    p.on_load_more(); p.on_load_more(); assert s.log[-1] == ("page", b"h", "hash", 7) and len(s.pending) == 1


def test_filter_covers_all_loaded_rows_and_resets():
    p, v, s = hash_panel([Page([[b"alpha", b"1"], [b"beta", b"2"]], 7, 99), Page([[b"ALPS", b"3"]], None, 99)])
    n = len(s.log)
    p.on_filter_changed("alp")
    assert [r[0] for r in v.last("show_table")[1]] == ["alpha", "ALPS"]
    left, badges, more = v.last("set_footer")
    assert left == "2 matches in 3 loaded rows" and "Filter covers loaded rows only" in badges and more == ""
    p.on_filter_changed("zzz"); assert v.last("show_table")[1] == [] and "No loaded rows match" in v.last("set_footer")[0]
    p.on_prev_page(); assert v.last("set_pager") == (False,)  # paging is off while filtering
    p.on_filter_changed(""); assert len(v.last("show_table")[1]) == 1 and len(s.log) == n
    p.on_filter_changed("beta"); p.open(b"h")
    assert v.last("set_filter_text") == ("",)


def test_filter_then_load_more_reapplies():
    p, v, s = hash_panel([Page([[b"alpha", b"1"]], 7, 99)])
    p.on_filter_changed("alp"); assert v.last("set_footer")[2] == "Load 1 more"
    p.on_load_more(); s.ok(Page([[b"alps", b"2"]], None, 99))
    assert [r[0] for r in v.last("show_table")[1]] == ["alpha", "alps"]


def test_json_mode_is_local_and_validates_once_complete():
    p, v, s = mk(); p.open(b"k")
    body = b'{"id":12345678901234567890,"a":1.10,"a":2}'
    s.ok(ValueHead(b"k", "string", -1, len(body))); s.ok(body)
    n = len(s.log)
    p.on_mode_changed("json")
    text = v.last("show_text")[0]
    assert '"id": 12345678901234567890' in text and '"a": 1.10' in text and "json" in v.last("show_text")[1]
    assert "Duplicate keys shown as stored" in v.last("set_footer")[1] and v.last("set_footer")[0].startswith("Valid JSON")
    assert v.last("set_json_options") == (True, False)
    p.on_minify_toggled(True); assert v.last("show_text")[0] == '{"id":12345678901234567890,"a":1.10,"a":2}'
    assert len(s.log) == n


def test_json_invalid_keeps_original_text_and_banner():
    p, v, s = mk(); p.open(b"k"); s.ok(ValueHead(b"k", "string", -1, 7)); s.ok(b'{"a": }')
    p.on_mode_changed("json")
    assert v.last("show_text")[0] == '{"a": }' and "Not valid JSON" in v.last("set_banner")[0]
    assert "line 1, column 7" in v.last("set_banner")[0] and "Invalid JSON" in v.last("set_footer")[1]


def test_json_partial_load_is_not_reported_invalid():
    p, v, s = mk(); size = MAX_STRING_VIEW
    p.open(b"k"); s.ok(ValueHead(b"k", "string", -1, size)); s.ok(b'{"a": "' + b"x" * (CHUNK - 7))
    p.on_mode_changed("json")
    assert "can't be checked until the whole value is loaded" in v.last("set_banner")[0]
    assert "Partial" in v.last("set_footer")[1] and "Invalid JSON" not in v.last("set_footer")[1]


def test_a_json_value_opens_in_the_json_view_when_the_setting_is_on():
    raw = b'{"a":"\\u06a9","b":1.10}'
    for on, mode in ((True, "json"), (False, "text")):
        p, v, s = mk()
        p.set_options(500, on, True)
        p.open(b"k"); s.ok(ValueHead(b"k", "string", -1, len(raw))); s.ok(raw)
        assert v.last("set_controls")[1] == mode
    for other in (b"12", b"{broken", b"plain"):
        p, v, s = mk()
        p.set_options(500, True, True)
        p.open(b"k"); s.ok(ValueHead(b"k", "string", -1, len(other))); s.ok(other)
        assert v.last("set_controls")[1] == "text"


def test_the_escape_setting_changes_only_what_is_shown():
    raw = b'{"a":"\\u06a9","b":1.10}'
    p, v, s = mk()
    p.set_options(500, True, True)
    p.open(b"k"); s.ok(ValueHead(b"k", "string", -1, len(raw))); s.ok(raw)
    assert "\u06a9" in v.last("show_text")[0]
    n = len(s.log)
    p.set_options(500, True, False)
    assert v.last("show_text")[0] == '{\n  "a": "\\u06a9",\n  "b": 1.10\n}'
    p.on_minify_toggled(True)
    assert v.last("show_text")[0] == raw.decode()
    assert len(s.log) == n and p._data == raw                    # no read, and the bytes are the stored ones


def test_changing_rows_per_page_reads_an_open_collection_again():
    p, v, s = mk()
    p.open(b"h"); s.ok(ValueHead(b"h", "hash", -1, 2)); s.ok(Page([[b"f", b"v"]], None, 1))
    p.set_options(50, False, True)
    assert s.log[-1] == ("open", b"h")


def test_a_reply_larger_than_a_page_is_cut_into_pages_without_reading_again():
    p, v, s = mk()
    p.set_options(50, False, True)
    p.open(b"h"); s.ok(ValueHead(b"h", "hash", -1, 120))
    s.ok(Page([[b"f%d" % i, b"v"] for i in range(120)], None, 120))     # a small hash arrives in one reply
    shown = lambda: v.last("show_table")[1]
    assert len(shown()) == 50 and v.last("set_footer")[2] == "Next 50"
    n = len(s.log)
    p.on_load_more(); assert shown()[0][0] == "f50" and len(shown()) == 50
    p.on_load_more(); assert shown()[0][0] == "f100" and len(shown()) == 20 and v.last("set_footer")[2] == ""
    p.on_prev_page(); assert shown()[0][0] == "f50"
    assert len(s.log) == n


def test_pages_stay_in_step_when_a_reply_is_a_little_larger_than_asked():
    p, v, s = mk()
    p.set_options(50, False, True)
    p.open(b"s"); s.ok(ValueHead(b"s", "set", -1, 130))
    s.ok(Page([[b"m%d" % i] for i in range(52)], 7, 130))
    p.on_load_more()                                                    # 2 rows are waiting: read the rest first
    s.ok(Page([[b"m%d" % i] for i in range(52, 104)], 9, 130))
    assert [r[0] for r in v.last("show_table")[1]][::49] == ["m50", "m99"]
