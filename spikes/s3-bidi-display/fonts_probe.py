"""S3 font evaluation: coverage of Arabic-script code points per installed family (via Qt) and
which family Qt/fontconfig actually uses for Persian text with a monospace data font.
Usage: QT_QPA_PLATFORM=offscreen python fonts_probe.py"""
import json, os, pathlib, subprocess, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics, QRawFont, QTextLayout, QGuiApplication
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)
REQ = {
    "arabic_letters_0621_064A": [c for c in range(0x0621, 0x064B) if c not in range(0x063B, 0x0640)],  # 063B-063F unassigned
    "persian_extra_pe_che_zhe_gaf_kaf_yeh": [0x067E, 0x0686, 0x0698, 0x06AF, 0x06A9, 0x06CC],
    "persian_digits": list(range(0x06F0, 0x06FA)),
    "arabic_indic_digits": list(range(0x0660, 0x066A)),
    "harakat_064B_0652": list(range(0x064B, 0x0653)),
    "arabic_punct_comma_semi_q_percent_decsep": [0x060C, 0x061B, 0x061F, 0x066A, 0x066B, 0x066C],
    "tatweel": [0x0640],
    "urdu_extra": [0x0679, 0x0688, 0x0691, 0x06BA, 0x06BE, 0x06C1, 0x06D2],
    "format_ZWNJ_ZWJ_LRM_RLM": [0x200C, 0x200D, 0x200E, 0x200F],
    "presentational_forms_B_sample": [0xFEB3, 0xFEFC, 0xFEE3],
}
out = {"platform": QGuiApplication.platformName()}
def fc_cover(cps):
    r = subprocess.run(["fc-list", ":charset=" + " ".join(f"{c:x}" for c in cps), "family", "file"], capture_output=True, text=True).stdout
    return sorted({line.split(":")[1].strip().split(",")[0] if ":" in line else line for line in r.splitlines()})
# NOTE: QFontMetrics.inFontUcs4 answered True for symbol fonts (cmex10...) so it is NOT used; fontconfig charset query is.
out["fontconfig_families_covering_all_of_group"] = {k: fc_cover(v) for k, v in REQ.items()}
allneeded = [c for k in ("arabic_letters_0621_064A", "persian_extra_pe_che_zhe_gaf_kaf_yeh", "persian_digits", "arabic_indic_digits", "harakat_064B_0652", "tatweel") for c in REQ[k]]
out["fontconfig_families_covering_persian_arabic_core"] = fc_cover(allneeded)
def fc_missing(family, cps):
    miss = []
    for c in cps:
        r = subprocess.run(["fc-list", f":family={family}:charset={c:x}", "family"], capture_output=True, text=True).stdout.strip()
        if not r:
            miss.append(f"U+{c:04X}")
    return miss
out["missing_core_codepoints"] = {f: fc_missing(f, allneeded) for f in ("DejaVu Sans Mono", "DejaVu Sans", "Noto Sans Arabic", "Noto Naskh Arabic", "Noto Kufi Arabic")}
out["font_file_sizes_bytes"] = {os.path.basename(p): os.path.getsize(p) for p in __import__("glob").glob("/usr/share/fonts/truetype/noto/Noto*Arabic*-Regular.ttf") + __import__("glob").glob("/usr/share/fonts/truetype/dejavu/DejaVuSans*.ttf")}
for fam in ("monospace", "sans-serif", "DejaVu Sans Mono", "Noto Mono", "Ubuntu Mono"):
    lay = QTextLayout("سلام دنیا می‌خواهم ۱۲۳ پچژگ", QFont(fam, 13))
    lay.beginLayout(); ln = lay.createLine(); ln.setLineWidth(2000); lay.endLayout()
    used = sorted({r.rawFont().familyName() for r in lay.glyphRuns()})
    out.setdefault("fallback_used", {})[fam] = used
out["fc_match_monospace_lang_fa"] = subprocess.run(["fc-match", "-s", "monospace:lang=fa", "family", "file"], capture_output=True, text=True).stdout.splitlines()[:6]
out["fc_match_sans_lang_fa"] = subprocess.run(["fc-match", "-s", "sans-serif:lang=fa", "family", "file"], capture_output=True, text=True).stdout.splitlines()[:6]
d = pathlib.Path(__file__).parent / "results"; d.mkdir(exist_ok=True)
(d / f"fonts_{out['platform']}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
print(json.dumps(out, indent=1, ensure_ascii=False))
sys.stdout.flush(); os._exit(0)  # avoid a teardown segfault seen with QTextLayout objects alive at interpreter exit
