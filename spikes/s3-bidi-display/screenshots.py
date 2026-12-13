"""Render review sheets with QWidget.grab() (no window is shown). PNGs go to screenshots/<platform>/.
Usage: QT_QPA_PLATFORM=offscreen|xcb|wayland python screenshots.py [--full]
--full renders every direction x invisible-mode combination (offscreen only is recommended)."""
import hashlib, json, pathlib, sys

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE))
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import QApplication, QGridLayout, QLabel, QPlainTextEdit, QVBoxLayout, QWidget
from bidi_display import ValueViewer

app = QApplication(sys.argv)
plat = QGuiApplication.platformName()
out = HERE / "screenshots" / plat
out.mkdir(parents=True, exist_ok=True)
entries = json.loads((HERE / "corpus.json").read_text())["entries"]
txt = lambda e: "".join(map(chr, e["cps"]))
# review set: single-line, not long, not structural
review = [e for e in entries if e["category"] not in ("long", "structure") and "\n" not in txt(e) and txt(e)][:200]
PAGE = 36
pages = [review[i:i + PAGE] for i in range(0, len(review), PAGE)]
FONT = QFont("monospace", 13)   # data font = system monospace; Persian falls back via fontconfig (see README)


def sheet(ents, direction, mode, width=820, font=FONT):
    v = ValueViewer()
    v.setFont(font)
    v.setInvisibleMode(mode)
    v.setDirection(direction)
    v.setValue("\n".join(txt(e) for e in ents))
    v.resize(width, 26 * len(ents) + 30)
    return v


index = {}
hashes = {}
combos = [(d, m) for d in ("ltr", "auto", "rtl") for m in ("off", "overlay", "inline", "native")] if "--full" in sys.argv else [("auto", "off"), ("ltr", "off"), ("rtl", "off")]
for pi, ents in enumerate(pages, 1):
    index[f"p{pi}"] = [{"line": i + 1, "id": e["id"], "note": e["note"] or e["category"]} for i, e in enumerate(ents)]
    for d, m in combos:
        v = sheet(ents, d, m)
        img = v.grab().toImage()
        name = f"sheet_p{pi}_{d}_{m}.png"
        img.save(str(out / name))
        hashes[name] = hashlib.sha256(bytes(img.constBits())).hexdigest()[:16]
        v.deleteLater()

# side-by-side comparison of the four invisible-character renderings (LTR and RTL base)
ids = [e for e in entries if e["invisible_expected"] and e["category"] not in ("long", "structure") and "\n" not in txt(e)][:22]
for d in ("ltr", "rtl"):
    root = QWidget()
    g = QGridLayout(root)
    for col, m in enumerate(("off", "native", "overlay", "inline")):
        h = QLabel(f"<b>{m}</b> (base {d})")
        g.addWidget(h, 0, col)
        v = ValueViewer(); v.setFont(QFont("monospace", 12)); v.setInvisibleMode(m); v.setDirection(d)
        v.setValue("\n".join(txt(e) for e in ids))
        v.setMinimumSize(430, 22 * len(ids) + 40)
        g.addWidget(v, 1, col)
    root.resize(1800, 22 * len(ids) + 110)
    img = root.grab().toImage()
    img.save(str(out / f"invisible_compare_{d}.png"))
    hashes[f"invisible_compare_{d}.png"] = hashlib.sha256(bytes(img.constBits())).hexdigest()[:16]
    index[f"invisible_compare_{d}"] = [{"line": i + 1, "id": e["id"], "note": e["note"] or e["category"]} for i, e in enumerate(ids)]

# font comparison sheet: same lines, different data fonts
sample = [e for e in entries if e["category"] in ("persian", "arabic") and "\n" not in txt(e) and len(txt(e)) < 80][:14]
root = QWidget(); g = QGridLayout(root)
fonts = ["monospace", "monospace + Noto Sans Arabic for Arabic runs", "DejaVu Sans", "Noto Sans Arabic", "Noto Naskh Arabic", "Noto Kufi Arabic"]
for k, fam in enumerate(fonts):
    g.addWidget(QLabel(f"<b>{fam}</b>"), 0, k % 2 + 0 if False else (k % 2))
for k, fam in enumerate(fonts):
    r, c = divmod(k, 2)
    box = QWidget(); bl = QVBoxLayout(box); bl.setContentsMargins(0, 0, 0, 0)
    bl.addWidget(QLabel(f"<b>{fam}</b>"))
    v = ValueViewer(); v.setFont(QFont("monospace" if fam.startswith("monospace") else fam, 14)); v.setDirection("auto")
    if "+" in fam:
        v.setScriptFont("Noto Sans Arabic")
    v.setValue("\n".join(txt(e) for e in sample)); v.setMinimumSize(520, 26 * len(sample) + 20)
    bl.addWidget(v)
    g.addWidget(box, r, c)
root.resize(1100, 3 * (26 * len(sample) + 70))
img = root.grab().toImage(); img.save(str(out / "fonts_compare.png"))
hashes["fonts_compare.png"] = hashlib.sha256(bytes(img.constBits())).hexdigest()[:16]
(out / "index.json").write_text(json.dumps(index, indent=1, ensure_ascii=False))
(out / "hashes.json").write_text(json.dumps(hashes, indent=1))
print(plat, "wrote", len(hashes), "images to", out)
