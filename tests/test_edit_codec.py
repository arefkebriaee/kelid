import random

import pytest

from kelid.domain.edit_codec import (EscapeError, byte_summary, from_escaped, text_diff, text_edit_blocker, to_escaped)


def test_escape_round_trip_for_every_byte_and_random_binary():
    assert from_escaped(to_escaped(bytes(range(256)))) == bytes(range(256))
    rnd = random.Random(7)
    for _ in range(300):
        b = bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 80)))
        assert from_escaped(to_escaped(b)) == b


def test_raw_escapes_are_ascii_only():
    for s in ("سلام\u200c", "a\u00a0b\u2028", "\U0001F600", "tab\there \"q\" \\"):
        e = to_escaped(s.encode())
        assert e.isascii() and from_escaped(e) == s.encode()


def test_escape_round_trip_for_unicode_text_untouched():
    for s in ("سلام‌دنیا", "é é", "٣٤٥ 345", "يك ی ك ک", "a‮b", "\U0001F600"):
        assert from_escaped(to_escaped(s.encode())) == s.encode()        # code points kept, no normalization


@pytest.mark.parametrize("bad", ["\\", "a\\", "\\x", "\\x1", "\\xZZ", "\\q"])
def test_bad_escapes_are_refused(bad):
    with pytest.raises(EscapeError):
        from_escaped(bad)


def test_text_edit_blockers():
    assert text_edit_blocker("سلام‌".encode()) == ""
    assert text_edit_blocker("plain\nlines".encode()) == ""
    for bad in (b"\xff\xfe", b"a\x00b", b"a\r\nb", "a b".encode(), "a b".encode()):
        assert text_edit_blocker(bad)


def test_summary_and_diff():
    s = byte_summary(b"hello world", b"hello brave world")
    assert (s["first_diff"], s["added"], s["removed"], s["identical"]) == (6, 6, 0, False)
    assert byte_summary(b"x", b"x")["identical"] is True
    d = text_diff(b"a\nb\nc", b"a\nB\nc")
    assert "-b" in d and "+B" in d
    assert text_diff(b"same", b"same") == []


def test_display_form_keeps_quotes_backslashes_and_text():
    from kelid.domain.edit_codec import show_bytes
    assert show_bytes(b'{"a": "b\\c"}') == '{"a": "b\\c"}'
    assert show_bytes(b"x\x00\xffy\n") == "x\\x00\\xffy\n"
    assert show_bytes("سلام".encode()) == "سلام"
