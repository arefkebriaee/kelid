"""Cross-platform layout comparison: per corpus string and direction, the x position of every
logical cursor stop (QTextLine.cursorToX), rounded to 0.5 px. Differences between QPA platforms
show up here independent of theme/colour differences in the PNGs.
Usage: QT_QPA_PLATFORM=... python layout_fingerprint.py ; python layout_fingerprint.py --compare"""
import json, pathlib, sys, hashlib
HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE))
res = HERE / "results"; res.mkdir(exist_ok=True)
if "--compare" in sys.argv:
    fps = {p.stem.split("_", 1)[1]: json.loads(p.read_text()) for p in res.glob("layout_*.json")}
    base = fps.pop("offscreen")
    for plat, d in fps.items():
        diff = [k for k in base["fp"] if base["fp"][k] != d["fp"].get(k)]
        print(plat, "differs from offscreen in", len(diff), "of", len(base["fp"]), "string/direction cases", diff[:20], "| font:", d["font"], "vs", base["font"])
    sys.exit()
from PySide6.QtGui import QFont, QGuiApplication, QTextLine, QFontInfo
from PySide6.QtWidgets import QApplication, QPlainTextEdit
from bidi_display import ValueViewer
app = QApplication(sys.argv)
plat = QGuiApplication.platformName()
entries = json.loads((HERE / "corpus.json").read_text())["entries"]
v = ValueViewer(); v.setFont(QFont("monospace", 13)); v.setLineWrapMode(QPlainTextEdit.NoWrap); v.resize(4000, 200)
fp = {}
f = lambda x: x[0] if isinstance(x, tuple) else x
for e in entries:
    t = "".join(map(chr, e["cps"]))
    if "\n" in t or "\r" in t or e["category"] == "long" or not t:
        continue
    for d in ("ltr", "auto", "rtl"):
        v.setDirection(d); v.setValue(t); v.grab()
        ln = v.document().begin().layout().lineAt(0)
        xs = [round(f(ln.cursorToX(i)) * 2) / 2 for i in range(len(t.encode("utf-16-le")) // 2 + 1)]
        fp[f"{e['id']}/{d}"] = hashlib.md5(json.dumps(xs).encode()).hexdigest()[:10]
info = QFontInfo(QFont("monospace", 13))
(res / f"layout_{plat}.json").write_text(json.dumps({"font": info.family(), "fp": fp}, indent=0))
print(plat, len(fp), "cases; monospace resolves to", info.family())
