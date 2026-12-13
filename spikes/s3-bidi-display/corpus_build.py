"""Builds corpus.json: the S3 bidi corpus with code-point-exact expectations.

Strings are written with explicit \\u escapes wherever invisibility or script
identity matters. The output stores code points as integers so that no editor,
terminal or JSON library can silently normalise them. Expectations derived here
use only `unicodedata` and the explicit tables below (never the viewer code).
"""
import json
import pathlib
import unicodedata

HERE = pathlib.Path(__file__).parent

# Explicit, hand-maintained expectation: which code points the "invisible
# characters" mode must label. Independent of the viewer's implementation.
EXPECT_INVISIBLE = {
    0x00A0: "NBSP", 0x00AD: "SHY", 0x061C: "ALM", 0x180E: "MVS",
    0x200B: "ZWSP", 0x200C: "ZWNJ", 0x200D: "ZWJ", 0x200E: "LRM", 0x200F: "RLM",
    0x2028: "LS", 0x2029: "PS", 0x202A: "LRE", 0x202B: "RLE", 0x202C: "PDF",
    0x202D: "LRO", 0x202E: "RLO", 0x202F: "NNBSP", 0x2060: "WJ",
    0x2066: "LRI", 0x2067: "RLI", 0x2068: "FSI", 0x2069: "PDI", 0xFEFF: "BOM",
    0x0085: "NEL", 0x2002: "ENSP", 0x2003: "EMSP", 0x2009: "THSP", 0x200A: "HSP",
    0x3000: "IDSP", 0x2061: "FA", 0x2062: "IT", 0x2063: "IS", 0x2064: "IP",
    0x1D173: "BMBEG",  # musical symbol begin beam (Cf)
}
CTRL_VISIBLE_AS_PICTURE = set(range(0, 0x20)) - {0x09, 0x0A, 0x0D} | {0x7F}  # CR handled separately
BIDI_CONTROLS = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))
# (ALM/LRM/RLM are marks, not the "embedding/override/isolate" controls of FR-VAL-016.)

C = []  # (category, text, note)


def add(cat, text, note=""):
    C.append((cat, text, note))


ZW = "‌"
# --- Persian ------------------------------------------------------------
add("persian", "سلام دنیا")
add("persian", "سلام")
add("persian", "پرداخت با موفقیت انجام شد")
add("persian", "کاربر گرامی، خوش آمدید!")
add("persian", "گچ‌پژ چای ژاله")  # پ چ ژ گ + ZWNJ
add("persian", "می" + ZW + "خواهم", "ZWNJ in verb prefix")
add("persian", "کتاب" + ZW + "ها", "ZWNJ plural")
add("persian", "خانه" + ZW + "‌ام", "double ZWNJ")
add("persian", "نمی" + ZW + "دانم که او کجا" + ZW + "ست")
add("persian", "ایران، تهران، خیابان آزادی")
add("persian", "علی‌اکبر و فاطمه‌زهرا")
add("persian", "آب و هوای امروز: آفتابی")
add("persian", "ئ ؤ أ إ ة ك ي ی ک", "Arabic vs Persian yeh/kaf mixed (must stay distinct)")
add("persian", "كیف ك" + "ي", "Arabic kaf (U+0643) and yeh (U+064A) inside Persian")
add("persian", "این یک متن بلند فارسی است که باید در چند خط شکسته شود و ترتیب منطقی آن در کپی حفظ گردد. " * 3, "long wrapping paragraph")
add("persian", "\n".join(["خط اول", "خط دوم", "line three", "خط چهارم"]), "multi-line mixed")
# --- Arabic -------------------------------------------------------------
add("arabic", "مرحبا بالعالم")
add("arabic", "السلام عليكم ورحمة الله وبركاته")
add("arabic", "اَلسَّلامُ عَلَيْكُمْ", "harakat (combining marks)")
add("arabic", "بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", "Quranic marks")
add("arabic", "ســـلام", "tatweel U+0640")
add("arabic", "ﺳﻼﻣ", "Arabic presentational forms (must stay as-is)")
add("arabic", "ﷺ ﷻ", "ligature code points")
add("arabic", "لا لأ لإ لآ", "lam-alef ligature inputs")
add("arabic", "العدد ٣٤٥ هو ثلاثمائة", "Arabic-Indic digits")
add("arabic", "تم الدفع: ١٢٣٫٤٥ ريال", "Arabic decimal separator U+066B")
add("arabic", "؜" + "مرحبا" + "؜", "ALM")
add("arabic", "اردو زبان: کیا حال ہے؟ پاکستان", "Urdu letters")
add("arabic", "דוגמה בעברית שלום", "Hebrew")
# --- Digits -------------------------------------------------------------
add("digits", "۰۱۲۳۴۵۶۷۸۹", "Persian digits U+06F0..06F9")
add("digits", "٠١٢٣٤٥٦٧٨٩", "Arabic-Indic digits U+0660..0669")
add("digits", "0123456789", "Latin digits")
add("digits", "۱۲۳ 123 ١٢٣", "three digit scripts side by side")
add("digits", "قیمت: ۱٬۲۳۴٫۵۶ تومان")
add("digits", "قیمت: 1,234.56 تومان")
add("digits", "شماره تلفن: +98 21 1234 5678")
add("digits", "کد ملی ۰۰۱۲۳۴۵۶۷۸")
add("digits", "مبلغ 1000 ریال برابر ۱۰۰ تومان است")
add("digits", "2026-12-12 تاریخ ۱۴۰۵/۰۹/۲۱")
add("digits", "۴۲:۵:۱۰", "digits with colon separators")
add("digits", "١٢٣٤٥ abc ۶۷۸۹۰", "")
# --- Mixed LTR/RTL ------------------------------------------------------
add("mixed", "Hello سلام World دنیا")
add("mixed", "user:42:پروفایل", "key-like with colon delimiters")
add("mixed", "user:سارا:profile")
add("mixed", "cache:کاربر:۴۲:data")
add("mixed", "session:علی:token=abc123")
add("mixed", "نام: Ali Reza، سن: 30")
add("mixed", "این فایل config.json را باز کن")
add("mixed", "(سلام) [دنیا] {خوب} <بد>", "mirrored brackets in RTL")
add("mixed", "a(b)c سلام (d)e", "")
add("mixed", "سلام, world! test: ok.", "neutral punctuation at run boundaries")
add("mixed", "abc،def؛ghi؟", "Arabic punctuation after LTR")
add("mixed", "http://example.com/مسیر/فایل?x=۱&y=2", "URL with Persian")
add("mixed", "email: علی@example.com", "")
add("mixed", "price=۱۰۰ USD", "")
add("mixed", "{\"name\": \"علی\", \"age\": 30, \"city\": \"تهران\"}", "JSON object")
add("mixed", "[\"سلام\", \"hello\", \"مرحبا\"]", "JSON array")
add("mixed", "SELECT * FROM users WHERE name = 'محمد';", "SQL")
add("mixed", "path:/home/علی/اسناد/report.txt")
add("mixed", "A" + "ب" * 3 + "C" + "د" * 3 + "E", "alternating runs")
add("mixed", "אבג abc דהו 123 זחט", "Hebrew/Latin/digits")
add("mixed", "123 سلام 456", "digits around RTL")
add("mixed", "سلام 123 دنیا", "digit run between RTL")
add("mixed", "سلام -123 دنیا", "minus sign before digits")
add("mixed", "100% تخفیف", "percent")
add("mixed", "x = ۱ + ۲ = ۳", "arithmetic")
add("mixed", "؟؟؟ ... !!!", "neutral only (RTL punctuation)")
add("mixed", "   ", "spaces only")
add("mixed", "abc", "pure LTR")
add("mixed", "سلام\nHello\nمرحبا\nWorld", "alternating lines for AUTO")
add("mixed", "\n\nسلام\n\nhello\n", "blank lines")
add("mixed", "hello\nسلام", "LTR first line then RTL")
add("mixed", "۱۲۳\nabc", "digit-first paragraph (weak chars: AUTO falls to LTR)")
add("mixed", "(۱۲۳) سلام", "paren + digits first")
add("mixed", "⁦سلام⁩ hello", "isolate first (first-strong skips isolate)")
# --- ZWNJ / ZWJ / LRM / RLM --------------------------------------------
add("marks", "‌سلام", "leading ZWNJ")
add("marks", "سلام‌", "trailing ZWNJ")
add("marks", "‌‌‌", "only ZWNJ")
add("marks", "ک‍ی", "ZWJ between letters")
add("marks", "ب‍ب‍ب", "ZWJ forcing joins")
add("marks", "ب‌ب‌ب", "ZWNJ breaking joins")
add("marks", "ab‎cd", "LRM")
add("marks", "سلام‏(abc)‏", "RLM around LTR text")
add("marks", "abc‏def‎", "mixed marks")
add("marks", "‏سلام hello‎", "RLM start, LRM end")
add("marks", "‎سلام", "LRM at start of RTL text (AUTO -> LTR)")
add("marks", "‏abc", "RLM at start of LTR text (AUTO -> RTL)")
add("marks", "a​⁠b", "ZWSP + word joiner")
add("marks", "\ufeffبوم", "BOM / ZWNBSP at start")
add("marks", "soft­hyphen", "SHY")
add("marks", "؜سلام", "ALM start")
# --- Bidi controls ------------------------------------------------------
add("bidi-ctl", "abc‭def‬", "LRO ... PDF")
add("bidi-ctl", "abc‮def‬", "RLO ... PDF: reverses display")
add("bidi-ctl", "‪سلام‬", "LRE")
add("bidi-ctl", "‫hello‬", "RLE")
add("bidi-ctl", "‮", "lone RLO")
add("bidi-ctl", "abc‮", "unterminated RLO")
add("bidi-ctl", "‪‫‬‭‮‬", "all five embedding controls")
add("bidi-ctl", "⁦abc⁩", "LRI PDI")
add("bidi-ctl", "⁧abc⁩", "RLI PDI")
add("bidi-ctl", "⁨سلام abc⁩", "FSI PDI")
add("bidi-ctl", "⁦⁧⁨⁩⁩⁩", "all isolates nested")
add("bidi-ctl", "⁩abc", "stray PDI")
add("bidi-ctl", "‬ abc", "stray PDF")
add("bidi-ctl", 'if access_level != "user‮ ⁦// Check if admin⁩ ⁦"', "Trojan Source style (CVE-2021-42574 pattern)")
add("bidi-ctl", "invoice_‮txt.exe", "RLO filename spoof")
add("bidi-ctl", "admin‮⁦", "RLO then LRI")
add("bidi-ctl", "‫‫سلام‬‬", "nested RLE")
add("bidi-ctl", "a‭b‮c‪d‫e‬‬‬‬", "deep nesting then closers")
# --- NBSP and spaces ----------------------------------------------------
add("space", "a b", "NBSP (Qt copy turns it into a space: see findings)")
add("space", "سلام دنیا", "NBSP in Persian")
add("space", "   ", "only NBSP")
add("space", "a b", "narrow NBSP")
add("space", "1 000 000", "thin spaces in number")
add("space", "a　b", "ideographic space")
add("space", "a b c", "en/em space")
add("space", "tab\there\tx", "tabs")
add("space", "trailing space ", "")
add("space", " leading space", "")
add("space", "double  space", "")
# --- Structural / control (Redis values are arbitrary bytes) -----------
add("structure", "line1\r\nline2", "CRLF")
add("structure", "line1\rline2", "lone CR")
add("structure", "line1 line2", "U+2028 line separator")
add("structure", "line1 line2", "U+2029 paragraph separator")
add("structure", "a\x00b", "NUL")
add("structure", "a\x0bb\x0cc", "VT and FF")
add("structure", "a\x1bb\x7fc", "ESC and DEL")
add("structure", "a\x85b", "NEL U+0085")
add("structure", "end\n", "trailing newline")
add("structure", "", "empty string")
add("structure", "\n", "single newline")
add("structure", "<b>x</b><script>alert(1)</script>", "must be literal text (FR-VAL-016)")
add("structure", "<span dir='rtl'>سلام</span> &amp; &lt;", "HTML-looking; must stay literal")
# --- Emoji / astral -----------------------------------------------------
add("emoji", "\U0001F600")
add("emoji", "hello \U0001F600 سلام \U0001F4A9 world")
add("emoji", "\U0001F468‍\U0001F469‍\U0001F467", "ZWJ family sequence")
add("emoji", "\U0001F1EE\U0001F1F7 \U0001F1FA\U0001F1F8", "regional indicator flags")
add("emoji", "\U0001F44D\U0001F3FD", "skin tone modifier")
add("emoji", "1️⃣ #️⃣", "keycap sequences")
add("emoji", "سلام \U0001F44B", "emoji after RTL")
add("emoji", "\U0001F44B ‏‮سلام‬", "emoji + RLM + RLO")
add("emoji", "\U00010000 \U0010FFFF", "astral non-emoji incl. max cp")
add("emoji", "\U0001D173a", "astral Cf (musical begin beam)")
# --- Normalization / identity pairs (round-trip, FR-VAL-015) -----------
add("normalization", "é", "NFC e-acute")
add("normalization", "é", "NFD e-acute (must stay distinct from previous)")
add("normalization", "أ", "Arabic alef-hamza NFC")
add("normalization", "أ", "alef + hamza above NFD")
add("normalization", "ﬁ", "fi ligature (NFKC would change)")
add("normalization", "Ⅰ", "roman numeral one (NFKC would change)")
add("normalization", "ی", "Persian yeh")
add("normalization", "ي", "Arabic yeh (must not unify with Persian)")
add("normalization", "ک", "Persian kaf")
add("normalization", "ك", "Arabic kaf (must not unify with Persian)")
add("normalization", "۱۲۳ ١٢٣ 123", "digit scripts (must not be converted)")
# --- Long / stress -------------------------------------------------------
add("long", "سلام " * 400, "2000+ cps one wrapping line")
add("long", ("abc " + "سلام ") * 200 + "\n" + "x" * 3000, "long mixed + very long unbreakable line")

# --- build ---------------------------------------------------------------


def first_strong_rtl(text):
    """P2/P3 (UAX #9) per paragraph, isolates skipped. Returns per-line list.
    Lines split on \\n, \\r\\n, \\r, U+2028, U+2029, U+0085 as the viewer shows them."""
    import re
    lines = re.split("\r\n|\r|\n| | |\x85", text)
    out = []
    for ln in lines:
        depth = 0
        res = "ltr"  # default when no strong char
        for ch in ln:
            bc = unicodedata.bidirectional(ch)
            if bc in ("LRI", "RLI", "FSI"):
                depth += 1
            elif bc == "PDI":
                depth = max(0, depth - 1)
            elif depth == 0 and bc in ("L",):
                res = "ltr"
                break
            elif depth == 0 and bc in ("R", "AL"):
                res = "rtl"
                break
        out.append(res)
    return out


def build():
    entries = []
    for i, (cat, text, note) in enumerate(C):
        cps = [ord(c) for c in text]
        inv = [[j, cp, EXPECT_INVISIBLE[cp]] for j, cp in enumerate(cps) if cp in EXPECT_INVISIBLE]
        entries.append({
            "id": f"{i:03d}",
            "category": cat,
            "note": note,
            "cps": cps,  # authoritative: the exact code points
            "invisible_expected": inv,  # [index, cp, label]
            "bidi_controls_expected": any(cp in BIDI_CONTROLS for cp in cps),  # FR-VAL-016 flag
            "auto_dirs_expected": first_strong_rtl(text),  # per line, UAX#9 P2/P3
        })
    return entries


if __name__ == "__main__":
    ents = build()
    assert len(ents) >= 100, len(ents)
    (HERE / "corpus.json").write_text(json.dumps({"count": len(ents), "entries": ents}, ensure_ascii=True, indent=0))
    cats = {}
    for e in ents:
        cats[e["category"]] = cats.get(e["category"], 0) + 1
    print(len(ents), "strings", cats)
