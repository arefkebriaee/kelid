# S3: Bidi value rendering, display only (THROWAWAY spike)

Feeds: ADR-0001 (Widgets vs QML), FR-VAL-013 to -016 display design, `03-design-system.md` section 8.
Run on: Ubuntu 24.04, Qt 6.12.1 (PySide6 6.12.1), Wayland session with X11 available, 2026-12-12.
Everything below was measured on this machine; nothing is from memory unless marked **verify**.

## Question

Does Qt's text engine, plus a thin layer of our own, render Persian/Arabic/mixed text in correct visual order in a
read-only `QPlainTextEdit` with LTR / AUTO / RTL base direction, let the user select and copy the **exact code
points**, and offer an "invisible characters" mode that keeps copy exact? Editing questions (caret, edit-then-save,
reverse mapping while editing) are Release 2 and are **not** answered here.

## Setup

| Item | Value |
|---|---|
| Corpus | `corpus_build.py` writes `corpus.json`: 156 strings, 11 categories, code points stored as integers plus expectations (invisible positions, bidi-control flag, per-line AUTO direction from UAX #9 P2/P3 computed with `unicodedata`, independent of the viewer) |
| Viewer | `bidi_display.py`: `ValueViewer(QPlainTextEdit)`, read-only; direction ltr/auto/rtl; invisible mode off/native/overlay/inline |
| Tests | `test_s3.py` (2352 checks), `layout_fingerprint.py`, `fonts_probe.py`, `stock_copy_by_mode.py`, `probe_alignment.py`, `screenshots.py`; `run_all.sh` reproduces all |
| Reference UBA | `python-bidi` 0.6.6 vendored in `.deps/` (dev only, independent implementation) |
| Platforms | `offscreen` (automation), `xcb`, `wayland`. **No window is ever shown** and the real clipboard is never touched on xcb/wayland (copy is verified through `createMimeDataFromSelection()`, the object `copy()` puts on the clipboard); a real clipboard round trip runs on offscreen only |

## Method (design under test)

The original `str` is the single source of truth. The `QTextDocument` holds a **display string** derived from it, and every
display code point carries an original range (or `None` for inserted label characters). Copy never asks Qt for text: it maps the
selection back to an original slice (`createMimeDataFromSelection` override), writing `text/plain` plus a byte-exact
`application/x-kelid-text` channel. Three ways to show invisible characters were built and compared:

| Approach | How | Keeps shaping/bidi effect of the real char | Copy exact | Readability |
|---|---|---|---|---|
| **native** `QTextOption.ShowDefaultIgnorables` | Qt flag | n/a | as stock | **Shows nothing** for ZWNJ/ZWJ/LRM/RLM/bidi controls in our fonts (screenshot `invisible_compare_*.png`, column 2); NBSP stays a plain gap. Fails FR-VAL-014 |
| **overlay** (paint labelled pills over `cursorRect` of each invisible char) | document text unchanged | **Yes**, exactly (ZWJ still joins, RLO still reverses) | Yes by construction; with the mapping also for CR/PS/NEL glyph substitution | Pills sit in the line gap, so they overlap the previous line, adjacent ones need a nudge, and at the line start they clip at the left edge. Needs line-height headroom; not pretty, not wrong |
| **inline** (keep the char, insert `[ZWNJ]` in an LTR isolate after it) | document text longer than original | Bidi effect kept; **a ZWJ's joining is broken by the inserted label** (see `ک[ZWJ]ی`) | **Only with the mapping**: stock copy is inexact for 60 of 156 strings (labels leak into the clipboard) | Most legible; labels take space and shift wrapping |

**Which keeps copy exact?** Overlay needs the least machinery (stock copy is already as exact as with the mode off), inline cannot work
without a custom copy. But *both* need the custom copy anyway, because stock Qt copy is itself inexact (finding 1).

## Results against the plan's success criteria (S3 row, section 3)

| Criterion | Verdict | Evidence / reason |
|---|---|---|
| Corpus of at least 100 strings covering the listed classes (GM-8) | **PASS** | 156 strings: Persian 16, Arabic 13, digits 12, mixed 34, marks (ZWNJ/ZWJ/LRM/RLM/ALM/BOM/ZWSP) 16, bidi controls (all of U+202A-202E, U+2066-2069, Trojan-Source pattern) 18, spaces/NBSP 11, structure (CRLF, CR, U+2028/9, NUL, HTML-looking) 13, emoji (ZWJ family, flags, keycaps) 10, normalization pairs 11, long 2. Coverage asserted in `test_corpus_size_and_coverage` |
| Visual order correct in LTR, AUTO, RTL (read-only `QPlainTextEdit`) | **PASS (automated), owner review pending** | Qt vs `python-bidi` on letters+digits, 120 single-line strings per direction: 0 unexplained mismatches. Residual: ids 018/024 (lam-alef ligature, two code points one glyph: x tie, measurement ambiguity) and 116 (TAB: python-bidi differs from UAX #9 L2 by hand, Qt agrees with L2). Not machine-checkable: shaping quality, mark placement, neutrals/brackets mirroring look |
| AUTO = per-paragraph first strong | **PASS with one deviation** | 154/156 match UAX #9 P2/P3. Deviation (ids 074, 100): a paragraph that *starts with an isolate* (LRI/FSI) is resolved by Qt from the isolate's content instead of skipping it |
| Selection works and copy yields exact code points (FR-VAL-013, -015), all modes | **PASS with our copy override; FAIL for stock Qt copy** | 156 strings x 3 directions x 4 modes full selection exact, plus ~500 random sub-selections against an independent UTF-16 slicing oracle (offscreen, xcb, wayland). Real clipboard round trip exact on offscreen. Stock copy corrupts 8 strings (finding 1). **Not automated: mouse-drag selection and Ctrl+C in a visible window** (no window shown); owner/manual check |
| Invisible mode shows ZWNJ, bidi controls, NBSP distinctly, copy still exact (FR-VAL-014) | **PASS for overlay and inline; FAIL for Qt-native** | Labels for 34 code point classes incl. all required ones; `invisible_expected` matched for all 156 strings; screenshots `invisible_compare_ltr.png` / `_rtl.png`. Auto-enable for U+202A-202E and the "contains bidirectional control characters" flag (FR-VAL-016): the **detector** is tested (`contains_bidi_controls`), the notice/banner is UI work, not built |
| Values never rendered as HTML (FR-VAL-016) | **PASS** | only `setPlainText`; `<b>x</b><script>` shown literally; mime data never carries HTML |
| Font fallback chosen (bundled data font with Arabic coverage, verify licence/size; fontconfig otherwise) | **PASS for a decision, licence NOT VERIFIED** | see Fonts |
| A Persian reader reviews screenshots | **NOT TESTABLE by me** | owner review list below |
| Behaviour checked under X11 and Wayland (NFR-PLAT-003) | **PASS for layout, NOT TESTABLE for interaction** | identical to offscreen: all 2352 checks pass on xcb and wayland; layout fingerprint (x of every cursor stop, 432 string/direction cases) identical across the three platforms; same fonts chosen. Pixel hashes differ only because Wayland/GNOME applies the dark theme (PNG colours), not layout. Not covered: visible window, IME, real clipboard/selection ownership on a desktop, HiDPI and fractional scaling |

## Findings that change the design (all reproducible)

1. **Stock `QPlainTextEdit` copy is not code-point exact.** It turns NBSP (U+00A0) into a space, CRLF/CR/U+2028/U+2029 into `\n`, and
   drops a leading U+FEFF (8 of 156 corpus strings; `test_default_qt_copy_is_NOT_exact...`). Redis values can contain all of these. A custom copy from the original string
   is mandatory; `QMimeData.text()` itself also loses a leading U+FEFF, hence the extra byte-exact `application/x-kelid-text`. Plain `text/plain` consumers will
   still see no BOM (clipboard transport limit; document it).
2. `QTextDocument` strips a leading U+FEFF at load. Workaround in the viewer: stand-in U+2060 at position 0, mapped back.
3. **AUTO alignment**: `QPlainTextEdit` ignores per-block alignment, so in AUTO every paragraph stays left-aligned even when its direction is RTL.
   `QTextEdit` (rich document layout, still fed with `setPlainText`) aligns AUTO paragraphs to their own start side natively (`probe_alignment.py`: RTL paragraph x=594, LTR x=4).
   LTR/RTL modes work with the document-level option (RTL is right aligned). Decision for the owner/ADR-0001: accept left-aligned AUTO in `QPlainTextEdit`, or use `QTextEdit` for the value viewer
   (more memory/slower on huge documents; the large-data spec paginates, **verify** against S1/S2 numbers).
4. Qt AUTO deviates from UAX #9 P2 for isolate-first paragraphs (above). Cheap fix if it matters: compute first-strong ourselves and use LTR/RTL per view; it is a per-view, not per-paragraph, switch in a plain-text viewer anyway.
5. **Font fallback does not do what the design doc assumes.** With a monospace data font, Qt uses `DejaVu Sans Mono` for Persian too (it *has* Arabic glyphs, so fontconfig fallback is never consulted).
   Result in `fonts_compare.png`: letters render but connected words look broken/spaced (fixed-width cells). Proportional `DejaVu Sans` and all `Noto` Arabic fonts render correctly.
   Fix prototyped and tested (`ValueViewer.setScriptFont`): apply a Persian-capable family only to Arabic-script runs via `QTextCharFormat` (display only; copy unaffected, tests pass). See screenshot panel 2.
6. Inline labels break joining across a ZWJ; overlay does not. Overlay is the better default for "does this text contain ZWNJ/ZWJ?" on Persian; inline is the better fallback where overlap hurts (e.g. dense tables).

## Fonts on this machine (`fonts_probe.py`, `results/fonts_*.json`)

* Fonts covering the Persian/Arabic core set (Arabic letters, پ چ ژ گ ک ی, both digit sets, harakat, tatweel) per fontconfig:
  DejaVu Sans, DejaVu Sans Mono, Noto Kufi Arabic, Noto Naskh Arabic (+UI), Noto Nastaliq Urdu, Noto Sans Arabic (+UI). (U+063B-063F are unassigned and excluded.)
  `QFontMetrics.inFontUcs4` reports true for symbol fonts here, so coverage was taken from fontconfig, not Qt.
* `monospace` resolves to DejaVu Sans Mono on xcb, wayland and offscreen alike; `sans-serif` to Noto Sans Arabic UI for Persian text.
* Installed files: Noto Sans Arabic 244 KB, Noto Naskh Arabic 176 KB, Noto Kufi Arabic 177 KB, DejaVu Sans 760 KB (regular weights; Ubuntu `fonts-noto-core` / `fonts-dejavu`). Whether the user's Ubuntu has them is **not guaranteed** (minimal installs): this is the case for bundling.
* **Recommendation**: bundle one Arabic-script font in `font.family.data` for the value viewers and apply it with `setScriptFont` to Arabic-script runs, keeping the monospace font for Latin/digits/punctuation. Candidates: Vazirmatn (named in the design system; OFL 1.1, size ~hundreds of KB per weight, **verify** exact version/size/licence text and bundling terms before ADR), or Noto Sans Arabic (OFL 1.1, 244 KB here, **verify**). Both licences are believed OFL but I did not read the licence files from upstream: **verify**; OFL also forbids selling the font alone and requires the licence text in the AppImage/deb (S4 packaging).
* fontconfig fallback alone is acceptable as a *fallback*, not as the plan: it is only reached for code points the primary font lacks.

## Items that need the owner (a Persian reader / native speaker)

Open `screenshots/offscreen/sheet_p{1..4}_auto_off.png` (also `_ltr_` and `_rtl_`), `fonts_compare.png`, `invisible_compare_*.png`; `screenshots/<platform>/index.json` maps line numbers to corpus ids.
Please judge:
1. Word shaping and joining in the monospace font vs the Arabic-run font (panel 1 vs panel 2 of `fonts_compare.png`): is monospace Persian acceptable at all?
2. ZWNJ words (ids 005 to 008, 075 to 076, 080), ZWJ (078, 079) and lam-alef (023): correct appearance? (ids 018, 024 flagged above are where my automated check is weakest.)
3. Digits: Persian vs Arabic-Indic glyph shapes (ids 024 to 039); mixed number/RTL ordering (038, 061, 062, 063) look right to a reader?
4. Brackets/punctuation mirroring in RTL (id 048, 050, 051), URL/path/JSON cases (052 to 057).
5. LTR vs AUTO vs RTL: is left-aligned AUTO acceptable (finding 3)? Is RTL right alignment what you expect?
6. Overlay vs inline label readability and whether the pills over text are acceptable.
7. Reference ordering for "reversed" bidi-control examples (092 RLO, 105 filename spoof, Trojan-Source 104): these look odd by design.

## Caveats

* Programmatic selection only; no real mouse/keyboard events and no visible window (kept off the owner's screen). Caret/selection behaviour while editing is Release 2.
* The visual-order check compares *letters and digits* only (neutrals, brackets, marks, emoji excluded) and uses a second implementation that has its own quirks.
* Screenshots use `QWidget.grab()`; grabbing without a shown window can differ from on-screen rendering for hinting/DPR. HiDPI untested.
* `QPlainTextEdit` positions equal display UTF-16 offsets; asserted (`characterCount() == display length`) for every string and mode.
* Performance of the mapping/regex run formatting on multi-MB values is not measured; the viewer would render only a window of a large value (section 9 of the design system).
* python-bidi is a Rust-backed wheel pulled from PyPI into `.deps/` (not the shared venv).

## Recommendation (feeds ADR-0001 and the FR-VAL design)

1. **Qt Widgets can do the display-only bidi requirement.** Nothing found argues for QML on bidi grounds; S3 does not block ADR-0001 = Widgets. (QML Text was not tested here.)
2. Adopt the **original-string + display-map + custom copy** pattern; make it a domain-level rule: *never read text back from a widget* (extends FR-VAL-015 to the clipboard).
3. Default invisible-character rendering: **overlay**, with **inline** as an alternative; do not use Qt's native flag.
4. Bundle an Arabic-script font and apply it to Arabic-script runs only (licence **verify**); keep default direction LTR as the design system says.
5. Decide AUTO alignment (QPlainTextEdit left-only vs QTextEdit) with the owner; add a follow-up unit for isolate-first AUTO if it matters.
6. Release 2 open items remain open: caret in mixed text, selection while editing, edit-then-save of normalized/unnormalized text, reverse mapping of overlay positions.
