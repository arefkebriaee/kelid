import os
import random

from kelid.domain.decoders import (REGISTRY, DecodeOptions, bidi_flags, escape_bytes, is_binary,
                                   reveal_invisible)
from kelid.domain.paging import Deduper, format_score

RAW, TEXT, HEX = REGISTRY["raw"], REGISTRY["text"], REGISTRY["hex"]
O = DecodeOptions()


def test_raw_all_256_bytes_are_visible_and_never_fffd():
    r = RAW.decode(bytes(range(256)), O)
    assert "�" not in r.text and not r.ok
    assert "\\x80" in r.text and "\\x00" in r.text and "\\xff" in r.text


def test_raw_random_binary_never_raises_or_fffd():
    rnd = random.Random(1)
    for _ in range(50):
        b = bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 4000)))
        assert "�" not in RAW.decode(b, O).text


def test_valid_utf8_is_ok_and_persian_kept():
    s = "سلام دنیا"
    r = RAW.decode(s.encode(), O)
    assert r.ok and r.text == s


def test_windows_1256_persian():
    data = "سلام".encode("windows-1256")
    r = TEXT.decode(data, DecodeOptions(encoding="windows-1256"))
    assert r.ok and r.text == "سلام"
    assert not TEXT.decode(data, O).ok                 # same bytes are not valid UTF-8


def test_text_invalid_shows_escapes_and_note():
    r = TEXT.decode(b"ab\xffcd", O)
    assert not r.ok and "\\xff" in r.text and r.note and "�" not in r.text


def test_unknown_encoding_is_a_failure_value():
    r = TEXT.decode(b"abc", DecodeOptions(encoding="nope"))
    assert not r.ok and "abc" in r.text


def test_bidi_flags_and_reveal():
    t = "a‌b‮c"
    assert bidi_flags(t) == frozenset({"invisible", "bidi-controls"})
    assert "<ZWNJ U+200C>" in reveal_invisible(t) and "<RLO U+202E>" in reveal_invisible(t)
    r = TEXT.decode(t.encode(), DecodeOptions(show_invisible=True))
    assert "<ZWNJ U+200C>" in r.text and "bidi-controls" in r.flags
    assert reveal_invisible("a b\n").startswith("a·b↵")


def test_hex_layout_and_window():
    r = HEX.decode(b"Hello, world!\x00\xff\x10ABC", O)
    first, second = r.text.split("\n")
    assert first.startswith("00000000:  48 65 6c 6c 6f 2c 20 77  6f 72 6c 64 21 00 ff 10")
    assert first.endswith("|Hello, world!...|") and second.startswith("00000010:  41 42 43") and second.endswith("|ABC|")
    big = bytes(range(256)) * 400
    w = HEX.decode(big, DecodeOptions(hex_start=16 * 100, hex_rows=2))
    assert w.text.count("\n") == 1 and w.text.startswith("00000640:")
    assert HEX.decode(b"", O).text == "" and HEX.decode(b"", O).note == "0 bytes"


def test_escape_and_binary_detection():
    assert escape_bytes(b"a\x00b\nc") == "a\\x00b\nc"
    assert is_binary(b"\xff\xfe") and is_binary(b"a\x00") and not is_binary("سلام\n".encode())


def test_large_value_is_fast_and_capped():
    r = TEXT.decode(os.urandom(1) * (4 << 20), O)
    assert len(r.text) <= (2 << 20) and "cut" in r.note


def test_deduper_and_scores():
    d = Deduper()
    assert d.filter([[b"a", b"1"], [b"b", b"2"]]) == [[b"a", b"1"], [b"b", b"2"]]
    assert d.filter([[b"a", b"x"], [b"c", b"3"]]) == [[b"c", b"3"]] and len(d) == 3
    assert format_score(b"0.1") == b"0.1" and format_score(b"1e+308") == b"1e+308"
    assert format_score(float("inf")) == b"inf" and format_score(float("-inf")) == b"-inf"
    assert format_score(0.1) == b"0.1" and format_score(3.0) == b"3" and format_score(1e22) == b"1e+22"
