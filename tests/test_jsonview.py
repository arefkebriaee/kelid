import json

from kelid.domain.jsonview import MAX_DEPTH, MAX_JSON_BYTES, format_json
from kelid.domain.paging import filter_rows


def fmt(b, **kw):
    return format_json(b, complete=kw.pop("complete", True), **kw)


def test_numbers_and_order_are_exact():
    r = fmt(b'{"z":12345678901234567890123,"a":1.10,"e":1E+3,"n":-0}')
    assert r.ok and r.text == '{\n  "z": 12345678901234567890123,\n  "a": 1.10,\n  "e": 1E+3,\n  "n": -0\n}'
    assert r.summary == "object, 4 keys"


def test_minify_has_no_whitespace_and_is_lossless():
    src = b'{"a": [1, 2.50, {"b": null}], "s": "x y"}'
    r = fmt(src, minify=True)
    assert r.text == '{"a":[1,2.50,{"b":null}],"s":"x y"}'
    assert json.loads(r.text) == json.loads(src)


def test_duplicate_keys_are_kept_and_noted():
    r = fmt(b'{"a":1,"a":2}')
    assert r.ok and r.text.count('"a"') == 2 and "duplicate-keys" in r.notes


def test_scalars_empty_containers_and_unicode():
    assert fmt(b"123").summary == "number" and fmt(b"true").summary == "boolean" and fmt(b"null").summary == "null"
    assert fmt(b'{"a":{},"b":[]}').text == '{\n  "a": {},\n  "b": []\n}'
    assert fmt('{"k":"سلام"}'.encode()).text == '{\n  "k": "سلام"\n}'
    assert fmt(b'"\\ud800"').ok                                   # lone surrogate must not break the text


def test_errors_have_line_and_column():
    r = fmt(b'{\n  "a": 1,\n  "b": }')
    assert not r.ok and (r.error.line, r.error.col) == (3, 8) and r.text == ""
    assert not fmt(b"{} x").ok                                    # extra data


def test_nan_and_infinity_are_refused_with_position():
    r = fmt(b'[1,\nNaN]')
    assert not r.ok and "non-finite" in r.notes and (r.error.line, r.error.col) == (2, 1)
    assert not fmt(b"-Infinity").ok


def test_bom_and_bad_utf8_and_empty():
    r = fmt(b"\xef\xbb\xbf[1]"); assert r.ok and "bom" in r.notes
    r = fmt(b'["\xff"]'); assert not r.ok and "bad-utf8" in r.notes and r.error.offset == 2
    r = fmt(b""); assert not r.ok and "empty" in r.notes and r.error is None


def test_depth_is_capped_without_crashing():
    deep = b"[" * (MAX_DEPTH + 50) + b"]" * (MAX_DEPTH + 50)
    r = fmt(deep); assert not r.ok and "depth" in r.notes
    assert fmt(b"[" * 5000 + b"]" * 5000).notes == frozenset({"depth"})   # parser recursion backstop
    assert fmt(b"[" * 50 + b"]" * 50).ok


def test_too_large_is_not_parsed():
    r = fmt(b"[" + b"1," * MAX_JSON_BYTES + b"1]"); assert not r.ok and "too-large" in r.notes


def test_partial_prefix_is_never_invalid_and_multibyte_split_is_ok():
    data = '{"k": "سلام'.encode()
    for cut in range(1, len(data)):
        r = fmt(data[:cut], complete=False)
        assert not r.ok and r.partial and r.error is None
    assert fmt(b'{"a":1}', complete=True).ok


def test_roundtrip_property():
    import random
    rnd = random.Random(7)

    def gen(d=0):
        k = rnd.randrange(7 if d < 4 else 4)
        if k == 0: return rnd.randrange(-10**6, 10**6)
        if k == 1: return rnd.random()
        if k == 2: return "".join(rnd.choice("ab \"\\é\n") for _ in range(rnd.randrange(6)))
        if k == 3: return rnd.choice([None, True, False])
        if k == 4: return [gen(d + 1) for _ in range(rnd.randrange(4))]
        return {str(i): gen(d + 1) for i in range(rnd.randrange(4))}
    for _ in range(200):
        v = gen()
        for mini in (False, True):
            r = fmt(json.dumps(v).encode(), minify=mini)
            assert r.ok and json.loads(r.text) == v


def test_filter_rows_is_case_insensitive_over_escaped_cells():
    rows = [[b"Alpha", b"1"], [b"beta", b"\xff"], [b"gamma", b"ALP"]]
    assert filter_rows(rows, "alp") == [0, 2]
    assert filter_rows(rows, "\\xff") == [1] and filter_rows(rows, "") == [0, 1, 2]
