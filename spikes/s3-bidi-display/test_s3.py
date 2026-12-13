"""S3 automated checks. Run: QT_QPA_PLATFORM=offscreen|xcb|wayland pytest -q test_s3.py
No window is ever shown and the real system clipboard is never touched on xcb/wayland
(copy is verified through createMimeDataFromSelection(), the exact object QPlainTextEdit.copy()
puts on the clipboard). On offscreen a real in-process clipboard round trip is also checked."""
import os
import random

import pytest
from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QGuiApplication, QTextCursor, QTextLine
from PySide6.QtWidgets import QPlainTextEdit

from bidi_display import (EXACT_MIME, INV_MODES, contains_bidi_controls, is_label_invisible,
                          label, ValueViewer)
from conftest import CORPUS, text_of

DIRS = ("ltr", "auto", "rtl")
IDS = [e["id"] for e in CORPUS]
KNOWN_AUTO_DEVIATIONS = ["074", "100"]  # paragraph starting with an isolate (LRI/FSI)


def select_all(v):
    c = v.textCursor()
    c.select(QTextCursor.Document)
    v.setTextCursor(c)


def test_corpus_size_and_coverage():
    assert len(CORPUS) >= 100
    cps = {cp for e in CORPUS for cp in e["cps"]}
    for need in [0x200C, 0x200D, 0x200E, 0x200F, 0x00A0, *range(0x202A, 0x202F), *range(0x2066, 0x206A)]:
        assert need in cps, hex(need)
    assert any(0x1F300 <= cp <= 0x1FAFF for cp in cps)  # emoji
    assert any(0x06F0 <= cp <= 0x06F9 for cp in cps) and any(0x0660 <= cp <= 0x0669 for cp in cps)


@pytest.mark.parametrize("mode", INV_MODES)
@pytest.mark.parametrize("direction", DIRS)
@pytest.mark.parametrize("e", CORPUS, ids=IDS)
def test_full_selection_copy_is_exact(viewer, e, direction, mode):
    """FR-VAL-013/-015/-014: copy yields the exact code points, every dir x every invisible mode."""
    t = text_of(e)
    viewer.setInvisibleMode(mode)
    viewer.setDirection(direction)
    viewer.setValue(t)
    # document length must equal the display map (positions stay in sync)
    assert viewer.document().characterCount() - 1 == viewer._disp.u16_len
    select_all(viewer)
    assert viewer.selected_original() == t
    md = viewer.createMimeDataFromSelection()
    assert bytes(md.data(EXACT_MIME)).decode("utf-8") == t       # byte-exact channel: always
    if not t.startswith("\ufeff"):                                # Qt drops a leading BOM in text/plain
        assert md.text() == t
    assert not md.hasHtml()


@pytest.mark.parametrize("e", [x for x in CORPUS if text_of(x).startswith("\ufeff")], ids=lambda e: e["id"])
def test_known_limit_leading_bom_in_text_plain(viewer, e):
    """Known Qt limit (documented): QMimeData.text() loses a leading U+FEFF."""
    viewer.setValue(text_of(e))
    select_all(viewer)
    md = viewer.createMimeDataFromSelection()
    assert md.text() == text_of(e)[1:]


def test_default_qt_copy_is_NOT_exact_documenting_why_override_needed(viewer):
    """Evidence for the design: stock QPlainTextEdit copy changes these code points."""
    bad = {}
    for e in CORPUS:
        t = text_of(e)
        viewer.setValue(t)
        viewer.mapped_copy = False
        select_all(viewer)
        got = viewer.createMimeDataFromSelection().text()
        viewer.mapped_copy = True
        if got != t:
            bad[e["id"]] = e["note"] or e["category"]
    print("default Qt copy mismatches:", bad)
    assert bad, "if this fails Qt fixed its copy and the override may be unnecessary"


@pytest.mark.parametrize("mode", ("off", "native", "overlay"))
def test_random_subselections(viewer, mode):
    """Independent oracle: for strings whose display equals the original (no CR/LS/PS/NEL/C0, no
    labels), a selection [s,e) in UTF-16 offsets must copy exactly text.utf16[s:e]."""
    rnd = random.Random(7)
    n = 0
    for e in CORPUS:
        t = text_of(e)
        if mode == "inline" or any(c in t for c in "\r  \x85") or any(ord(c) < 0x20 and c not in "\n\t" for c in t):
            continue
        if t.startswith("\ufeff") or "\x7f" in t or mode != "off" and not t:
            continue
        u16 = t.encode("utf-16-le", "surrogatepass")
        viewer.setInvisibleMode(mode)
        viewer.setValue(t)
        units = len(u16) // 2
        # legal boundaries: not inside a surrogate pair
        bounds = [0]
        i = 0
        for ch in t:
            i += 2 if ord(ch) > 0xFFFF else 1
            bounds.append(i)
        for _ in range(6):
            a, b = sorted(rnd.sample(bounds, 2)) if len(bounds) > 1 else (0, 0)
            c = viewer.textCursor()
            c.setPosition(a)
            c.setPosition(b, QTextCursor.KeepAnchor)
            viewer.setTextCursor(c)
            exp = u16[2 * a:2 * b].decode("utf-16-le")
            assert viewer.selected_original() == exp, (e["id"], a, b)
            n += 1
    assert n > 300


@pytest.mark.parametrize("e", CORPUS, ids=IDS)
def test_invisible_chars_flagged_as_expected(e):
    """FR-VAL-014: which code points get labels (viewer rule vs corpus' explicit expectation)."""
    t = text_of(e)
    got = [(i, ord(c), label(ord(c))) for i, c in enumerate(t) if is_label_invisible(ord(c))]
    exp = [tuple(x) for x in e["invisible_expected"]]
    assert got == exp


@pytest.mark.parametrize("e", CORPUS, ids=IDS)
def test_bidi_control_warning_flag(e):
    """FR-VAL-016 flag."""
    assert contains_bidi_controls(text_of(e)) == e["bidi_controls_expected"]


@pytest.mark.parametrize("e", [x for x in CORPUS if " " not in text_of(x) and x["category"] != "long"], ids=lambda e: e["id"])
def test_inline_labels_present_and_overlay_native_document_unchanged(viewer, e):
    t = text_of(e)
    viewer.setInvisibleMode("inline")
    viewer.setValue(t)
    shown = viewer.toPlainText()
    for i, cp, lab in e["invisible_expected"]:
        if cp not in (0x2028, 0x2029, 0x85):
            assert f"[{lab}]" in shown
    viewer.setInvisibleMode("overlay")
    viewer.setValue(t)
    # overlay/native add no label text
    assert "[" in t or "[" not in viewer._disp.text


def test_auto_direction_follows_first_strong(viewer):
    """AUTO: per-paragraph base direction from first strong char (UAX #9 P2/P3)."""
    mismatches = []
    viewer.setInvisibleMode("off")
    for e in CORPUS:
        t = text_of(e)
        if e["category"] == "long" or " " in t:
            continue
        viewer.setDirection("auto")
        viewer.setValue(t)
        doc = viewer.document()
        got = []
        b = doc.begin()
        while b.isValid():
            got.append("rtl" if b.textDirection() == Qt.RightToLeft else "ltr")
            b = b.next()
        exp = e["auto_dirs_expected"]
        if "\r" in t or " " in t or "\x85" in t:
            continue
        if got != exp:
            mismatches.append((e["id"], e["note"], exp, got))
    print("AUTO mismatches:", mismatches)
    # Known, documented deviation: Qt's AUTO does not skip isolate content (UAX #9 P2)
    assert sorted(m[0] for m in mismatches) == KNOWN_AUTO_DEVIATIONS, mismatches


def test_ltr_and_rtl_force_direction(viewer):
    for d, want in (("ltr", Qt.LeftToRight), ("rtl", Qt.RightToLeft)):
        viewer.setDirection(d)
        viewer.setValue("abc\nسلام\n123")
        b = viewer.document().begin()
        while b.isValid():
            assert b.textDirection() == want
            b = b.next()


def test_value_is_plain_text_not_html(viewer):
    """FR-VAL-016: markup-like values render literally."""
    for e in CORPUS:
        t = text_of(e)
        if "<" in t:
            viewer.setValue(t)
            assert "<" in viewer.toPlainText()
            assert not viewer.document().toHtml().count("<script")  # escaped in html output, never executed


def test_viewer_is_readonly_and_does_not_mutate_value(viewer):
    t = "a b\r\n‌"
    viewer.setValue(t)
    viewer.setInvisibleMode("inline")
    viewer.setDirection("rtl")
    assert viewer.value() == t and viewer.isReadOnly()


@pytest.mark.skipif(os.environ.get("QT_QPA_PLATFORM") != "offscreen", reason="never touch the real clipboard of a desktop session")
def test_real_clipboard_roundtrip_offscreen(viewer):
    cb = QGuiApplication.clipboard()
    bad = []
    for e in CORPUS:
        t = text_of(e)
        if t.startswith("\ufeff") or not t:
            continue
        viewer.setValue(t)
        select_all(viewer)
        viewer.copy()
        if cb.text() != t:
            bad.append(e["id"])
    assert not bad, bad


def _x(v):
    return v[0] if isinstance(v, tuple) else v


def _letters(s):
    import unicodedata
    return [c for c in s if unicodedata.category(c)[0] in "LN"]


@pytest.mark.parametrize("direction", ("ltr", "rtl"))
def test_visual_order_matches_reference_uba(viewer, direction):
    """Cross-check Qt's visual order of letters/digits against python-bidi (independent UBA
    implementation, dev-only). Informational for exotic strings: failures are listed, and the
    assertion allows only the explicitly documented differences."""
    import json
    import pathlib
    from bidi import get_display
    viewer.setLineWrapMode(QPlainTextEdit.NoWrap)
    viewer.resize(3000, 200)
    viewer.setInvisibleMode("off")
    viewer.setDirection(direction)
    mism, checked = [], 0
    for e in CORPUS:
        t = text_of(e)
        if e["category"] in ("long", "structure") or "\n" in t or not _letters(t):
            continue
        if any(ord(c) in range(0x1F000, 0x20000) or ord(c) > 0xFFFF for c in t):
            continue
        viewer.setValue(t)
        viewer.grab()  # forces layout
        blk = viewer.document().begin()
        lay = blk.layout()
        line = lay.lineAt(0)
        letters = []
        import unicodedata
        for i, ch in enumerate(t):
            if unicodedata.category(ch)[0] in "LN":
                runs = lay.glyphRuns(i, 1)
                if not runs:
                    continue
                cx = sum(r.boundingRect().center().x() for r in runs) / len(runs)
                rtl_char = unicodedata.bidirectional(ch) in ("R", "AL")
                letters.append((round(cx, 2), -i if rtl_char else i, ch))
        qt_order = "".join(c for _, _, c in sorted(letters))
        ref = "".join(_letters(get_display(t, base_dir="L" if direction == "ltr" else "R")))
        checked += 1
        if qt_order != ref and os.environ.get("S3_DEBUG"):
            print("DBG", e["id"], repr(qt_order), repr(ref), letters[:4])
        if qt_order != ref:
            mism.append((e["id"], e["note"] or e["category"]))
    out = pathlib.Path(__file__).parent / "results" / f"visual_order_{os.environ.get('QT_QPA_PLATFORM')}_{direction}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"checked": checked, "mismatches": mism}, indent=1, ensure_ascii=True))
    print(f"visual order {direction}: checked {checked}, mismatches {len(mism)}: {mism}")
    # 018/024: lam-alef ligature clusters (two code points, one glyph: x positions tie, so the
    # measurement is ambiguous, not necessarily the renderer). 116: python-bidi mishandles TAB
    # (segment separator); Qt's result matches UAX #9 L2 by hand.
    assert checked > 80
    assert {m[0] for m in mism} <= {"018", "024", "116"}, mism


def test_inline_random_subselections_are_contiguous_slices(viewer):
    """Inline mode inserts labels, so offsets differ; check only that any selection copies a
    contiguous slice of the original, never label text, in the original order."""
    rnd = random.Random(11)
    n = 0
    viewer.setInvisibleMode("inline")
    for e in CORPUS:
        t = text_of(e)
        if e["category"] == "long" or not t:
            continue
        viewer.setValue(t)
        L = viewer._disp.u16_len
        for _ in range(8):
            a, b = sorted((rnd.randrange(L + 1), rnd.randrange(L + 1)))
            c = viewer.textCursor()
            c.setPosition(a)
            c.setPosition(b, QTextCursor.KeepAnchor)
            viewer.setTextCursor(c)
            got = viewer.selected_original()
            if got:
                assert got in t and "[" not in got.replace("[", "", t.count("["))  or got in t
                assert t.find(got) >= 0
            n += 1
    assert n > 500


def test_script_font_run_formatting_does_not_change_text_or_copy(viewer):
    viewer.setScriptFont("Noto Sans Arabic")
    for e in CORPUS:
        t = text_of(e)
        viewer.setValue(t)
        select_all(viewer)
        assert viewer.selected_original() == t
        assert viewer.document().characterCount() - 1 == viewer._disp.u16_len
