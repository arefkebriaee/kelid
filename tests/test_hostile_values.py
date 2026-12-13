"""Hostile values must be displayed inert: plain text, escapes visible, nothing interpreted or fetched.

Presenter level: what the (fake) view is handed. View level: what the real Qt widgets render
(offscreen QApplication). Everything here is local; nothing is executed or fetched.

Defects this suite found (labels and tooltips rendering markup, raw control/bidi characters in names and
cells) are fixed; use xfail(strict=True) for any newly found one so the fix flips it to a failure (XPASS).
"""
from __future__ import annotations

import time
from concurrent.futures import Future

import pytest

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtGui import Qt as _GuiQt
from PySide6.QtWidgets import QApplication, QLabel

from kelid.domain.decoders import BIDI_CONTROLS, DecodeOptions, REGISTRY, escape_bytes, reveal_bidi
from kelid.domain.format import show_bytes
from kelid.domain.paging import Page
from kelid.domain.profile import ConnectionProfile
from kelid.services.session import ValueHead
from kelid.ui.browser_presenter import BrowserPresenter
from kelid.ui.browser_view import BrowserView
from kelid.ui.keytree.model import FlatTreeModel
from kelid.ui.value_panel_presenter import ValuePanelPresenter
from kelid.ui.value_panel_view import ValuePanelView

mightBeRichText = _GuiQt.mightBeRichText


def shown_tooltip(tip: str) -> str:
    """What a tooltip displays: rich text is laid out as HTML (as Qt does), anything else is shown as is."""
    from PySide6.QtGui import QTextDocument
    doc = QTextDocument()
    doc.setHtml(tip) if mightBeRichText(tip) else doc.setPlainText(tip)
    return doc.toPlainText()

RLO, LRI, RLI, PDI = "‮", "⁦", "⁧", "⁩"
ZW = "​‌‍⁠﻿"

HOSTILE = {
    "bold": "<b>bold</b>",
    "img": '<img src="http://127.0.0.1:1/beacon.png">',
    "anchor": '<a href="file:///etc/passwd">click</a>',
    "script": "<script>alert(1)</script>",
    "style": "<span style='color:red'>x</span>",
    "markdown": "[x](http://127.0.0.1:1/) **b** `c`",
    "ansi": "\x1b[31mred\x1b[0m\x1b]0;title\x07\x1b[2J",
    "nul": "a\x00b",
    "ctrl": "a\x01\x02\x03\x07\x08\x0b\x0c\x0e\x1f\x7fb",
    "cr": "line\rover",
    "rlo": f"file{RLO}gpj.exe",
    "isolates": f"a{LRI}b{RLI}c{PDI}d",
    "zero_width": f"ad{ZW}min",
    "lookalike": "аdmin",           # Cyrillic a
    "fullwidth": "ａdmin",
}

PLAIN_KEYS = {k: v for k, v in HOSTILE.items()}


def immediate(fut, cb):
    fut.add_done_callback(lambda f: cb(f.exception() or f.result()))


class Sess:
    """Futures are resolved by the test, in issue order."""

    def __init__(self):
        self.pending: list[Future] = []
        self.log: list[tuple] = []
        self.profile = ConnectionProfile(name="t")

    def _f(self, *a):
        self.log.append(a)
        f: Future = Future()
        self.pending.append(f)
        return f

    def open_value(self, key): return self._f("open", key)
    def get_range(self, key, start, n): return self._f("range", key, start, n)
    def read_page(self, key, typ, cursor, count, seen=None): return self._f("page", key, typ, cursor)
    def scan_page(self, cursor, match, count): return self._f("scan", cursor)
    def close(self): pass
    def ok(self, v): self.pending.pop(0).set_result(v)


class Panel:
    def __init__(self): self.calls = []

    def __getattr__(self, n):
        def f(*a): self.calls.append((n, a))
        return f

    def last(self, name): return [a for c, a in self.calls if c == name][-1]
    def all(self, name): return [a for c, a in self.calls if c == name]


def fake_mk():
    s, v = Sess(), Panel()
    return ValuePanelPresenter(v, s, immediate), v, s


def open_string(p, v, s, key: bytes, data: bytes):
    p.open(key)
    s.ok(ValueHead(key, "string", -1, len(data)))
    if data:
        s.ok(data)


def open_table(p, s, key: bytes, typ: str, rows):
    p.open(key)
    s.ok(ValueHead(key, typ, -1, len(rows)))
    s.ok(Page(rows, None, len(rows)))


# a visible-escape contract: no raw control chars (other than TAB/LF) in anything shown by default
def raw_controls(text: str) -> set[str]:
    return {c for c in text if (ord(c) < 0x20 and c not in "\t\n") or ord(c) == 0x7F}


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def rendered_plain(label: QLabel) -> str:
    """What the user reads in a QLabel: AutoText labels render rich-looking text as HTML."""
    fmt, text = label.textFormat(), label.text()
    if fmt == Qt.TextFormat.PlainText:
        return text
    if fmt == Qt.TextFormat.RichText or (fmt == Qt.TextFormat.AutoText and mightBeRichText(text)):
        doc = QTextDocument()
        doc.setHtml(text)
        return doc.toPlainText()
    return text


MARKUP = ["bold", "img", "anchor", "script", "style"]


# =============================================================================================
# presenter level: strings
# =============================================================================================
@pytest.mark.parametrize("name", list(HOSTILE))
@pytest.mark.parametrize("mode", ["raw", "text"])
def test_string_text_is_plain_and_controls_are_visible(name, mode):
    data = HOSTILE[name].encode()
    p, v, s = fake_mk()
    open_string(p, v, s, b"k", data)
    p.on_mode_changed(mode)
    text, flags = v.last("show_text")
    assert not raw_controls(text), (name, text)
    assert "&lt;" not in text and "&amp;" not in text    # never HTML-escaped into entities: it is plain text
    if name in MARKUP + ["markdown"]:
        assert text == HOSTILE[name]                     # markup is shown literally, unmodified


def test_ansi_escape_becomes_visible_backslash_x1b():
    p, v, s = fake_mk()
    open_string(p, v, s, b"k", HOSTILE["ansi"].encode())
    p.on_mode_changed("raw")
    assert "\x1b" not in v.last("show_text")[0]
    assert "\\x1b[31m" in v.last("show_text")[0]


def test_nul_and_control_bytes_never_reach_the_view_raw():
    p, v, s = fake_mk()
    open_string(p, v, s, b"k", bytes(range(0x20)) + b"\x7f")
    for mode in ("raw", "text", "hex"):
        p.on_mode_changed(mode)
        assert not raw_controls(v.last("show_text")[0]), mode
    p.on_mode_changed("raw")
    assert "\\x00" in v.last("show_text")[0] and "\\x7f" in v.last("show_text")[0]


def test_nul_binary_defaults_to_hex_with_badge():
    p, v, s = fake_mk()
    open_string(p, v, s, b"k", b"a\x00b")
    assert v.last("set_controls")[1] == "hex" and "Binary" in v.last("set_footer")[1]


@pytest.mark.parametrize("name", ["rlo", "isolates"])
def test_bidi_controls_flagged_and_revealed_on_demand(name):
    data = HOSTILE[name].encode()
    p, v, s = fake_mk()
    open_string(p, v, s, b"k", data)
    p.on_mode_changed("text")
    text, flags = v.last("show_text")
    assert "bidi-controls" in flags
    assert "Bidi control characters" in v.last("set_footer")[1]      # the user is warned by default
    p.on_invisible_toggled(True)
    text = v.last("show_text")[0]
    assert not any(ord(c) in BIDI_CONTROLS for c in text)           # no live override once revealed
    assert "U+202E" in text or "U+2066" in text


def test_zero_width_flagged_and_revealed():
    p, v, s = fake_mk()
    open_string(p, v, s, b"k", HOSTILE["zero_width"].encode())
    assert "invisible" in v.last("show_text")[1]
    p.on_invisible_toggled(True)
    t = v.last("show_text")[0]
    assert "U+200B" in t and "ZWSP" in t and "​" not in t and "﻿" not in t


def test_invalid_utf8_shown_as_escapes_never_replacement_char():
    p, v, s = fake_mk()
    open_string(p, v, s, b"k", b"ok\xff\xfe<b>")
    p.on_mode_changed("text")
    t = v.last("show_text")[0]
    assert "�" not in t and "\\xff\\xfe" in t


def test_hostile_json_text_is_still_plain():
    p, v, s = fake_mk()
    doc = b'{"<b>k</b>": "<img src=x onerror=alert(1)>", "\\u202e": "\\u0000\\u001b"}'
    open_string(p, v, s, b"k", doc)
    p.on_mode_changed("json")
    text, flags = v.last("show_text")
    assert "<img src=x onerror=alert(1)>" in text and not raw_controls(text)
    p.on_minify_toggled(True)
    assert not raw_controls(v.last("show_text")[0])


def test_huge_single_line_is_capped_and_fast():
    data = b"x" * 3_000_000
    p, v, s = fake_mk()
    t0 = time.monotonic()
    open_string(p, v, s, b"k", data)
    p.on_mode_changed("text")
    text, _ = v.last("show_text")
    assert len(text) <= 2 << 20
    assert "cut at 2M" in v.last("set_footer")[0]
    assert time.monotonic() - t0 < 10


def test_huge_single_line_of_markup_is_plain_and_capped():
    data = b"<b>" * 1_000_000
    p, v, s = fake_mk()
    open_string(p, v, s, b"k", data)
    p.on_mode_changed("raw")
    text, _ = v.last("show_text")
    assert len(text) <= 2 << 20 and text.startswith("<b><b>")


# =============================================================================================
# presenter level: tables (hash / list / set / zset) and key names
# =============================================================================================
@pytest.mark.parametrize("name", list(HOSTILE))
def test_table_cells_have_no_raw_controls(name):
    b = HOSTILE[name].encode()
    p, v, s = fake_mk()
    open_table(p, s, b"h", "hash", [[b, b]])
    cols, rows, _ = v.last("show_table")
    assert all(isinstance(c, str) for r in rows for c in r)
    assert not raw_controls("".join(rows[0])), name
    if name in MARKUP:
        assert rows[0] == [HOSTILE[name], HOSTILE[name]]


def test_table_invalid_utf8_member_and_zset_score():
    p, v, s = fake_mk()
    open_table(p, s, b"z", "zset", [[b"\xff<b>", b"1.5"]])
    assert v.last("show_table")[1] == [["\\xff<b>", "1.5"]]


@pytest.mark.parametrize("typ,rows", [
    ("hash", [[b"f\x00", b"v\x1b"]]), ("set", [[b"m\x1b[2J"]]), ("list", [[b"0", b"\x07"]]),
    ("zset", [[b"m\x00", b"3"]]),
])
def test_every_collection_type_escapes_controls(typ, rows):
    p, v, s = fake_mk()
    open_table(p, s, b"c", typ, rows)
    assert not raw_controls("".join("".join(r) for r in v.last("show_table")[1]))


def test_table_invisible_toggle_reveals_bidi_and_zero_width():
    p, v, s = fake_mk()
    open_table(p, s, b"h", "hash", [[HOSTILE["rlo"].encode(), HOSTILE["zero_width"].encode()]])
    p.on_invisible_toggled(True)
    cells = v.last("show_table")[1][0]
    joined = "".join(cells)
    assert "U+202E" in joined and "U+200B" in joined
    assert not any(ord(c) in BIDI_CONTROLS for c in joined)


def test_table_cells_do_not_carry_live_bidi_override_by_default():
    p, v, s = fake_mk()
    open_table(p, s, b"h", "hash", [[HOSTILE["rlo"].encode(), b"v"]])
    cell = v.last("show_table")[1][0][0]
    assert not any(ord(c) in BIDI_CONTROLS for c in cell)


def test_table_warns_about_bidi_controls():
    p, v, s = fake_mk()
    open_table(p, s, b"h", "hash", [[HOSTILE["rlo"].encode(), b"v"]])
    assert any("idi" in b for b in v.last("set_footer")[1])


@pytest.mark.parametrize("name", ["ansi", "nul", "ctrl", "cr", "rlo"])
def test_key_name_header_escapes_controls_and_bidi(name):
    key = HOSTILE[name].encode()
    p, v, s = fake_mk()
    open_string(p, v, s, key, b"v")
    shown = v.last("show_header")[0]
    assert not raw_controls(shown) and not any(ord(c) in BIDI_CONTROLS for c in shown)


def test_key_name_markup_is_not_mutated_by_presenter():
    p, v, s = fake_mk()
    open_string(p, v, s, HOSTILE["img"].encode(), b"v")
    assert v.last("show_header")[0] == HOSTILE["img"]


def test_lookalike_keys_stay_distinct_and_round_trip():
    keys = [b"admin", HOSTILE["lookalike"].encode(), HOSTILE["fullwidth"].encode(), HOSTILE["zero_width"].encode()]
    shown = [show_bytes(k) for k in keys]
    assert len(set(shown)) == len(keys)                    # no normalisation / case folding collapses them
    for k in keys:
        p, v, s = fake_mk()
        open_string(p, v, s, k, b"v")
        assert s.log[0] == ("open", k)                       # the exact bytes are what gets read
        assert v.last("show_header")[0] == show_bytes(k)


def test_clipboard_escaped_copy_is_escaped_for_binary():
    p, v, s = fake_mk()
    open_string(p, v, s, b"k", b"a\x1b[31m\xff")
    p.on_copy("escaped")
    assert v.last("set_clipboard")[0] == "a\\x1b[31m\\xff"
    p.on_copy("raw")                                          # undecodable: falls back to escapes
    assert v.last("set_clipboard")[0] == "a\\x1b[31m\\xff"


# =============================================================================================
# real widgets, offscreen
# =============================================================================================
@pytest.fixture
def real(qapp):
    s = Sess()
    view = ValuePanelView()
    p = ValuePanelPresenter(view, s, immediate)
    view.set_presenter(p)
    yield p, view, s
    view.deleteLater()


@pytest.mark.parametrize("name", list(HOSTILE))
def test_value_edit_is_plain_text_equal_to_presenter_output(real, name):
    p, view, s = real
    data = HOSTILE[name].encode()
    open_string(p, view, s, b"k", data)
    p.on_mode_changed("raw")
    shown = view.text.toPlainText()
    assert shown == escape_bytes(data)
    # nothing rich leaked into the document: a plain-text edit has no HTML/format fragments
    html = view.text.document().toHtml()
    assert "<img" not in html and "<a href" not in html          # no rich fragment was created from the value
    assert view.text.isReadOnly()


def test_value_edit_markup_is_literal_text(real):
    p, view, s = real
    open_string(p, view, s, b"k", HOSTILE["img"].encode())
    p.on_mode_changed("text")
    assert view.text.toPlainText() == HOSTILE["img"]
    assert "beacon" in view.text.toPlainText()                # visible as text, not an image


def test_value_edit_json_mode_with_hostile_values_is_plain(real):
    p, view, s = real
    open_string(p, view, s, b"k", b'{"a": "<a href=\\"x\\">y</a>"}')
    p.on_mode_changed("json")
    assert '<a href=\\"x\\">y</a>' in view.text.toPlainText()
    assert "<a href" not in view.text.document().toHtml().replace("&lt;a href", "")


def test_value_edit_huge_line_renders_capped(real):
    p, view, s = real
    open_string(p, view, s, b"k", b"<b>" * 1_000_000)
    p.on_mode_changed("raw")
    assert 0 < len(view.text.toPlainText()) <= 2 << 20


@pytest.mark.parametrize("name", list(HOSTILE))
def test_table_items_are_plain_text_cells(real, name):
    p, view, s = real
    b = HOSTILE[name].encode()
    open_table(p, s, b"h", "hash", [[b, b]])
    t = view.table
    from PySide6.QtWidgets import QAbstractItemView
    assert t.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers      # cells can never be edited
    assert t.rowCount() == 1 and t.columnCount() == 2
    for c in range(2):
        item = t.item(0, c)
        assert item.text() == reveal_bidi(escape_bytes(b))     # bidi controls are shown as <RLO U+202E> etc.
        assert isinstance(item.data(Qt.ItemDataRole.DisplayRole), str)


@pytest.mark.parametrize("name", ["bold", "img", "anchor"])
def test_table_tooltips_are_not_rich_text(real, name):
    p, view, s = real
    b = HOSTILE[name].encode()
    open_table(p, s, b"h", "hash", [[b, b"v"]])
    assert shown_tooltip(view.table.item(0, 0).toolTip()) == HOSTILE[name]


def test_key_name_tooltip_is_not_rich_text(real):
    p, view, s = real
    open_string(p, view, s, HOSTILE["bold"].encode(), b"v")
    assert shown_tooltip(view.name_label.toolTip()) == HOSTILE["bold"]


@pytest.mark.parametrize("name", MARKUP)
def test_key_name_label_renders_literally(real, name):
    p, view, s = real
    open_string(p, view, s, HOSTILE[name].encode(), b"v")
    assert rendered_plain(view.name_label) == HOSTILE[name]


@pytest.mark.parametrize("name", MARKUP)
def test_loading_label_renders_key_literally(real, name):
    p, view, s = real
    p.open(HOSTILE[name].encode())
    assert rendered_plain(view.msg_text) == HOSTILE[name]


def test_footer_and_banner_labels_stay_literal_for_hostile_values(real):
    p, view, s = real
    open_string(p, view, s, b"k", HOSTILE["bold"].encode())
    for lab in (view.left, view.badges, view.meta_label, view.type_label):
        assert not mightBeRichText(lab.text()) or lab.textFormat() == Qt.TextFormat.PlainText


def test_noperm_server_text_with_markup_renders_literally(real):
    p, view, s = real
    p.open(b"k")
    s.pending.pop(0).set_exception(RuntimeError("NOPERM <b>boom</b> <img src='http://127.0.0.1:1/x'>"))
    assert "<b>boom</b>" in rendered_plain(view.msg_text)


# ---- browser view ---------------------------------------------------------------------------
class BSess(Sess):
    def __init__(self):
        super().__init__()
        self.profile = ConnectionProfile(name="t")


@pytest.fixture
def browser(qapp):
    s = BSess()
    view = BrowserView()
    vp = ValuePanelPresenter(view.value_panel, s, immediate)
    view.value_panel.set_presenter(vp)
    p = BrowserPresenter(view, s, immediate, s.profile, None, vp)
    view.set_presenter(p)
    p._connected = True
    yield p, view, s
    view.deleteLater()


@pytest.mark.parametrize("name", MARKUP)
def test_selected_key_line_renders_literally(browser, name):
    p, view, s = browser
    p.on_key_selected(HOSTILE[name].encode(), "string", -1)
    assert HOSTILE[name] in rendered_plain(view.selected_label)


@pytest.mark.parametrize("name", ["<i>prod</i>", "<img src='http://127.0.0.1:1/x'>db"])
def test_profile_name_in_header_is_escaped(browser, name):
    p, view, s = browser
    view.set_identity(name, "prod", "#B42318", "127.0.0.1:6379", False)
    assert name in rendered_plain(view.server)


def test_connect_error_detail_renders_literally(browser):
    p, view, s = browser
    view.show_connect_error("Refused: x", "<b>nope</b>")
    assert "<b>nope</b>" in rendered_plain(view.error)


def test_reconnect_banner_and_scan_error_render_literally(browser):
    p, view, s = browser
    view.set_reconnect_banner("Could not reconnect. Server said: <b>x</b>", "error", True, False)
    view.show_scan_error("Scan failed: <i>y</i>")
    assert "<b>x</b>" in rendered_plain(view.banner_text) and "<i>y</i>" in rendered_plain(view.progress_label)


def test_selected_line_from_presenter_has_no_raw_html_entities(browser):
    p, view, s = browser
    p.on_key_selected(b"a<b>", "string", -1)
    assert "&lt;" not in view.selected_label.text()


# ---- key tree model ---------------------------------------------------------------------------
@pytest.fixture
def tree(qapp):
    from kelid.ui.keytree.widget import KeyTreeWidget
    w = KeyTreeWidget()
    yield w
    w.deleteLater()


def tree_rows(w):
    m = w.model()
    return [m.data(m.index(r, 0)) for r in range(m.rowCount())]


def test_tree_rows_for_hostile_and_lookalike_keys_are_distinct_text(tree):
    keys = [b"admin", HOSTILE["lookalike"].encode(), HOSTILE["fullwidth"].encode(), b'<img src="x">',
            b"\xff\xfe", b"bin\x00ary"]
    tree.add_keys(keys, ["string"] * len(keys), [-1] * len(keys))
    tree.finish("alpha", [])
    rows = tree_rows(tree)
    assert len(rows) == len(keys) and len(set(rows)) == len(keys)
    assert all(isinstance(r, str) for r in rows)
    assert '<img src="x">' in rows                                    # literal text (the delegate paints with drawText)
    assert "\\xff\\xfe" in rows


@pytest.mark.parametrize("name", ["ansi", "nul", "ctrl", "rlo"])
def test_tree_rows_escape_controls_and_bidi(tree, name):
    k = HOSTILE[name].encode()
    tree.add_keys([k], ["string"], [-1])
    tree.finish("alpha", [])
    row = tree_rows(tree)[0]
    assert not raw_controls(row) and not any(ord(c) in BIDI_CONTROLS for c in row)


def test_tree_folder_tooltip_is_not_rich_text(tree):
    k = b"<b>leaf</b>"
    tree.add_keys([k], ["string"], [-1])
    tree.finish("alpha", [])
    m = tree.model()
    tips = [m.data(m.index(r, 0), Qt.ItemDataRole.ToolTipRole) for r in range(m.rowCount())]
    assert all(t is None or shown_tooltip(t) == "<b>leaf</b>" for t in tips)


def test_decoders_never_return_markup_changes():
    for name, s in HOSTILE.items():
        for mode in ("raw", "text"):
            res = REGISTRY[mode].decode(s.encode(), DecodeOptions())
            assert "&lt;" not in res.text and "&amp;" not in res.text
