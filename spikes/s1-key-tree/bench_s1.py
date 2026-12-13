"""S1 harness: QTreeView + lazy KeyTreeModel, mem vs sqlite back-end.

Example:
  python bench_s1.py --backend mem --n 1000000 --source synthetic --out results/mem_1m_syn.json
  python bench_s1.py --backend sqlite --n 1000000 --source redis --redis-port P --db 1
  QT_QPA_PLATFORM=wayland python bench_s1.py ...      (real platform; default: offscreen)
"""
from __future__ import annotations
import argparse, gc, json, os, statistics, sys, tempfile, threading, time
from collections import deque

if "QT_QPA_PLATFORM" not in os.environ:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

import psutil
from PySide6.QtCore import QObject, QPoint, QTimer, Signal, Qt, QItemSelectionModel
from PySide6.QtWidgets import QApplication, QTreeView, QAbstractItemView

from keygen import gen_chunks
from trees import MemTree, SqliteTree
from keymodel import KeyTreeModel
from ui import RowDelegate, QSS


from PySide6.QtWidgets import QTableView, QHeaderView
from PySide6.QtCore import QModelIndex
from keymodel import FlatTreeModel, ROLE_ROW
from ui import INDENT


class FlatTableView(QTableView):
    """QTableView dressed as a tree: indentation + disclosure triangle drawn by the delegate."""
    def __init__(self):
        super().__init__()
        self.horizontalHeader().hide(); self.verticalHeader().hide()
        self.horizontalHeader().setStretchLastSection(True)
        self.verticalHeader().setDefaultSectionSize(RowDelegate.ROW_H)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.setShowGrid(False)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def mouseDoubleClickEvent(self, e):
        i = self.indexAt(e.position().toPoint())
        if i.isValid():
            self.toggle(i.row())
        e.accept()

    def mousePressEvent(self, e):
        i = self.indexAt(e.position().toPoint())
        if i.isValid():
            d = i.data(ROLE_ROW)
            if d[1] and abs(e.position().x() - (6 + d[5] * INDENT + 6)) < 10:
                self.toggle(i.row()); return
        super().mousePressEvent(e)

    def toggle(self, row):
        m = self.model()
        if m.is_expanded_row(row): m.collapse(row)
        else: m.expand(row)

    def keyPressEvent(self, e):
        r = self.currentIndex().row()
        if e.key() in (Qt.Key.Key_Right, Qt.Key.Key_Return) and r >= 0: self.model().expand(r)
        elif e.key() in (Qt.Key.Key_Left,) and r >= 0: self.model().collapse(r)
        else: super().keyPressEvent(e)


class Adapter:
    """Uniform operations over the two view/model combinations."""
    def __init__(self, kind, view, model):
        self.kind = kind; self.view = view; self.model = model

    # ---- Flat (QTableView) ----
    def expand(self, path):
        if self.kind == "flat":
            return self.model.expand_path(path)
        i = self.model.path_to_index(path)
        if i.isValid(): self.view.expand(i)
        return i.isValid()

    def collapse(self, path):
        if self.kind == "flat": self.model.collapse_path(path)
        else:
            i = self.model.path_to_index(path)
            if i.isValid(): self.view.collapse(i)

    def children(self, path):
        fid = 0
        for seg in path:
            fid = self.model.t.find_child_folder(fid, seg)
            if fid < 0: return 0
        return self.model.t.nchild(fid)

    def exists(self, path):
        fid = 0
        for seg in path:
            fid = self.model.t.find_child_folder(fid, seg)
            if fid < 0: return False
        return True

    def collapse_all(self):
        if self.kind == "flat": self.model.collapse_all()
        else: self.view.collapseAll()

    def expanded_paths(self):
        if self.kind == "flat": return self.model.expanded_paths()
        out = set()
        for fid in list(self.model.announced):
            if fid and self.view.isExpanded(self.model.index_for_fid(fid)):
                out.add(self.model.t.path_of(fid))
        return out

    def select_leaf(self, parent_path, key):
        if self.kind == "flat":
            r = self.model.find_row(parent_path, key)
            if r < 0: return False
            i = self.model.index(r)
        else:
            i = self.model.leaf_index(parent_path, key)
            if not i.isValid(): return False
        self.view.setCurrentIndex(i)
        self.view.scrollTo(i, QAbstractItemView.ScrollHint.PositionAtTop)
        return True

    def leaf_key_at(self, parent_path, row):
        fid = 0
        for seg in parent_path: fid = self.model.t.find_child_folder(fid, seg)
        return self.model.t.child(fid, row)[1]

    def selected_key(self):
        i = self.view.currentIndex()
        if not i.isValid(): return None
        if self.kind == "flat":
            ref, depth, fid, cr = self.model.ref_at(i.row())
            return ref[1]
        return self.model.t.child(i.internalId(), i.row())[1]

    def top_name(self):
        if self.kind == "flat":
            r = self.view.rowAt(2)
            return self.model.data(self.model.index(r)) if r >= 0 else None
        return self.model.data(self.view.indexAt(QPoint(5, 5)))

    def swap(self, tree2):
        if self.kind == "flat":
            self.model.set_tree(tree2)
        else:
            m2 = KeyTreeModel(tree2, self.view); self.view.setModel(None); self.model = m2; self.view.setModel(m2)

    def new_model_for(self, tree):
        return FlatTreeModel(tree, self.view) if self.kind == "flat" else KeyTreeModel(tree, self.view)


pc = time.perf_counter
PROC = psutil.Process()


def rss_mb() -> float:
    return PROC.memory_info().rss / 1e6


def pct(xs, p):
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))]


PREGEN = []
GC_MODE = os.environ.get('S1_GC', 'default')   # default | freeze
GC_PAUSES = []   # (generation, ms) of every cyclic-GC pass, recorded by a gc callback
_gc_t = [0.0]


def _gc_cb(phase, info):
    if phase == "start":
        _gc_t[0] = pc()
    else:
        GC_PAUSES.append((info["generation"], (pc() - _gc_t[0]) * 1000))


def gc_summary():
    g2 = [ms for g, ms in GC_PAUSES if g == 2]
    allp = [ms for g, ms in GC_PAUSES]
    return {"gc_passes": len(allp), "gc_gen2_passes": len(g2), "gc_max_ms": round(max(allp, default=0), 1),
            "gc_gen2_max_ms": round(max(g2, default=0), 1)}


class Heartbeat(QObject):
    """Event-loop watchdog: 5 ms timer; gap - 5 ms = time the UI thread was blocked."""
    def __init__(self):
        super().__init__()
        self.t = QTimer(self); self.t.setInterval(5); self.t.timeout.connect(self._tick)
        self.last = None; self.gaps = []

    def start(self):
        self.last = pc(); self.gaps = []; self.big = []; self.t_start = self.last; self.t.start()

    def stop(self):
        self.t.stop()

    def _tick(self):
        now = pc()
        g = max(0.0, now - self.last - 0.005); self.gaps.append(g); self.last = now
        if g > 0.05: self.big.append((round(now - self.t_start, 3), round(g * 1000)))

    def summary(self):
        g = [x * 1000 for x in self.gaps]
        return {"big_blocks_at_s_ms": self.big[:10], "ticks": len(g), "max_block_ms": round(max(g, default=0), 1),
                "p99_block_ms": round(pct(g, .99), 1),
                "blocks_gt50ms": sum(1 for x in g if x > 50), "blocks_gt100ms": sum(1 for x in g if x > 100)}


class Source(QObject):
    chunk = Signal(object)   # list[bytes]  (mem back-end: UI thread consumes)
    grown = Signal(object, int)   # dict/set of grown fids, total keys   (sqlite back-end)
    done = Signal()

    def __init__(self, args, tree=None):
        super().__init__()
        self.args = args; self.tree = tree; self.stop = False; self.cancelled_at = None
        self.th = threading.Thread(target=self.run, daemon=True)

    def chunks(self):
        a = self.args
        if a.source == "synthetic":
            if os.environ.get('S1_PREGEN'):
                yield from PREGEN
            else:
                yield from gen_chunks(a.n, 10_000)
        else:
            import redis
            r = redis.Redis("127.0.0.1", a.redis_port, db=a.db)
            cur = 0
            while True:
                cur, keys = r.scan(cur, count=10_000)
                if keys:
                    yield keys
                if cur == 0:
                    break

    def run(self):
        total = 0
        for ch in self.chunks():
            if self.stop:
                break
            total += len(ch)
            if self.tree is None:
                self.chunk.emit(ch)
            else:
                g = self.tree.add_keys(ch)
                self.grown.emit(set(g), total)
        self.done.emit()


class Ingest(QObject):
    """Drives ingestion for either back-end and keeps the model in sync."""
    finished = Signal()

    def __init__(self, args, tree, model, slice_ms=8.0, viewport=None):
        super().__init__()
        self.vp = viewport; self.a = args; self.tree = tree; self.model = model; self.slice = slice_ms / 1000
        self.q = deque(); self.pub_ms = []; self.slice_ms_log = []; self.dirty = set(); self.src_done = False; self.n = 0
        self.t0 = pc(); self.t_end = None; self.first_page_ms = None; self.signals = 0
        self.src = Source(args, tree if tree.kind == "sqlite" else None)
        self.src.done.connect(self._src_done)
        if tree.kind == "mem":
            self.src.chunk.connect(self.q.append)
        else:
            self.src.grown.connect(self._grown)
        self.pump = QTimer(self); self.pump.setInterval(0); self.pump.timeout.connect(self._slice)
        self.pub = QTimer(self); self.pub.setInterval(100); self.pub.timeout.connect(self._publish)

    def start(self):
        self.t0 = pc(); self.src.th.start(); self.pub.start()
        if self.tree.kind == "mem":
            self.pump.start()

    def _grown(self, fids, total):
        self.tree.invalidate(fids); self.dirty |= fids; self.n = total

    def _src_done(self):
        self.src_done = True
        if self.tree.kind == "sqlite":
            self.n = self.tree.total_keys() if self.n == 0 else self.n

    def _slice(self):
        if not self.q:
            if self.src_done:
                self._finish()
            return
        end = pc() + self.slice; _s0 = pc()
        while self.q and pc() < end:
            ch = self.q[0]
            take = ch[:500]; rest = ch[500:]
            self.dirty |= self.tree.add_keys(take); self.n += len(take)
            if rest: self.q[0] = rest
            else: self.q.popleft()
        self.slice_ms_log.append((pc() - _s0) * 1000)
        if self.first_page_ms is None and self.n >= 100:
            self.first_page_ms = (pc() - self.t0) * 1000

    def _publish(self):
        if GC_MODE == 'freeze':
            gc.freeze()          # move everything allocated so far out of the collector's reach (O(1))
        if self.dirty:
            d = self.dirty; self.dirty = set()
            t = pc(); self.signals += self.model.publish(d); self.pub_ms.append((pc() - t) * 1000)
            self.vp.update() if self.vp is not None else None
        if self.tree.kind == "sqlite" and self.src_done and not self.dirty:
            self._finish()

    def _finish(self):
        if self.t_end is not None:
            return
        self.t_end = pc(); self.pump.stop(); self.pub.stop()
        self._publish(); self.finished.emit()

    def cancel(self):
        self.src.stop = True


def pump(app, secs=0.0, until=None, timeout=3600):
    t = pc()
    while True:
        app.processEvents()
        if until is not None and until():
            return True
        if until is None and pc() - t >= secs:
            return True
        if pc() - t > timeout:
            return False
        time.sleep(0.001)


def frame_run(app, view, frames, step, label, interval_ms=0):
    """Scroll `step` scrollbar units per frame; each frame = setValue + synchronous repaint.
    Reports per-frame render cost and wall-clock inter-frame intervals."""
    sb = view.verticalScrollBar()
    cost = []; stamps = []
    v = sb.minimum(); sb.setValue(v)
    app.processEvents()
    direction = 1
    for i in range(frames):
        v += direction * step
        if v >= sb.maximum():
            v = sb.maximum(); direction = -1
        elif v <= sb.minimum():
            v = sb.minimum(); direction = 1
        t0 = pc()
        sb.setValue(v)
        view.viewport().repaint()
        t1 = pc()
        cost.append((t1 - t0) * 1000); stamps.append(t0)
        app.processEvents()
        if interval_ms:
            time.sleep(max(0, interval_ms / 1000 - (pc() - t0)))
    iv = [(stamps[i + 1] - stamps[i]) * 1000 for i in range(len(stamps) - 1)]
    cost_s = cost[5:] if len(cost) > 20 else cost  # drop warm-up frames
    iv_s = iv[5:] if len(iv) > 20 else iv
    p99 = pct(cost_s, .99)
    return {"label": label, "frames": len(cost_s), "rows": sb.maximum() + 1,
            "cost_ms_p50": round(statistics.median(cost_s), 2), "cost_ms_p99": round(p99, 2),
            "cost_ms_max": round(max(cost_s), 2),
            "fps_from_p99_cost": round(1000 / max(p99, 0.01), 1),
            "fps_from_max_cost": round(1000 / max(max(cost_s), 0.01), 1),
            "interval_ms_p50": round(statistics.median(iv_s), 2) if iv_s else None,
            "interval_ms_max": round(max(iv_s), 2) if iv_s else None,
            "fps_from_max_interval": round(1000 / max(max(iv_s), 0.01), 1) if iv_s else None}


def time_call(app, fn, view):
    """wall time of fn() followed by a synchronous paint (what the user waits for)."""
    t0 = pc(); fn(); app.processEvents(); view.viewport().repaint(); return (pc() - t0) * 1000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["mem", "sqlite"], default="mem")
    ap.add_argument("--view", choices=["tree", "flat"], default="flat", help="tree = QTreeView+KeyTreeModel, flat = QTableView+FlatTreeModel")
    ap.add_argument("--n", type=int, default=1_000_000)
    ap.add_argument("--source", choices=["synthetic", "redis"], default="synthetic")
    ap.add_argument("--redis-port", type=int); ap.add_argument("--db", type=int, default=0)
    ap.add_argument("--layout", choices=["tree", "flat"], default="tree", help="tree = delimiters ':' '/'; flat = no delimiter (all keys are root rows)")
    ap.add_argument("--attach", choices=["early", "late"], default="early")
    ap.add_argument("--plain", action="store_true", help="no QSS / custom delegate (comparison)")
    ap.add_argument("--scenarios", default="expand,scroll,refresh")
    ap.add_argument("--slice-ms", type=float, default=8.0)
    ap.add_argument("--out"); ap.add_argument("--hold", type=float, default=0)
    a = ap.parse_args()
    scen = set(a.scenarios.split(","))
    res = {"args": vars(a), "platform": os.environ["QT_QPA_PLATFORM"], "load_start": os.getloadavg()}
    delims = b":/" if a.layout == "tree" else b""

    if os.environ.get('S1_SWITCH'):
        sys.setswitchinterval(float(os.environ['S1_SWITCH']))
    app = QApplication(sys.argv)
    if a.view == "flat":
        view = FlatTableView()
    else:
        view = QTreeView(); view.setHeaderHidden(True); view.setUniformRowHeights(True)
        view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)
    view.resize(900, 700)
    if not a.plain:
        app.setStyleSheet(QSS)
        view.setItemDelegate(RowDelegate(view))
    view.show(); pump(app, 0.5)
    if os.environ.get('S1_WARM'):   # pre-warm glyph/font-fallback caches (Persian + binary-ish names)
        from PySide6.QtWidgets import QLabel
        lb = QLabel('کاربر:۱۲۳:نام_کاربری \\x00\\xff bin with space'); lb.show(); pump(app, 0.3); lb.close()
    gc.collect(); base_rss = rss_mb(); res["rss_baseline_mb"] = round(base_rss, 1)
    tmpdir = tempfile.mkdtemp(prefix="s1_", dir=os.environ.get("S1_TMP", "/tmp"))

    def make_tree(tag):
        return MemTree(delims) if a.backend == "mem" else SqliteTree(os.path.join(tmpdir, f"k_{tag}.db"), delims)

    tree = make_tree("a")
    ad = Adapter(a.view, view, None); ad.model = ad.new_model_for(tree); model = ad.model
    if a.attach == "early":
        view.setModel(model)
        model.rowCount()    # a visible empty QTreeView asks for the root row count on first paint; make it explicit
    hb = Heartbeat()
    if os.environ.get('S1_PREGEN'):
        PREGEN.extend(gen_chunks(a.n, 10_000)); base_rss = rss_mb()
    gc.callbacks.append(_gc_cb)

    # -------- ingest --------
    ing = Ingest(a, tree, model, a.slice_ms, view.viewport())
    state = {"done": False}
    ing.finished.connect(lambda: state.__setitem__("done", True))
    hb.start(); t_ing = pc(); ing.start()
    last_poke = [pc()]
    def poke():   # emulate a user scrolling around every 400 ms while keys stream in
        if pc() - last_poke[0] > 0.4 and a.attach == "early" and not os.environ.get('S1_NOPOKE'):
            last_poke[0] = pc()
            sb = view.verticalScrollBar(); sb.setValue(int(sb.maximum() * ((int(pc() * 7) % 10) / 10)))
        return state["done"]
    pump(app, until=poke, timeout=3 * 3600)
    ing_s = pc() - t_ing
    pump(app, 0.3)
    hb.stop()
    res["ingest"] = {"seconds": round(ing_s, 2), "keys_per_s": round(a.n / ing_s), "first_page_ms": ing.first_page_ms and round(ing.first_page_ms, 1),
                     "insert_signals": ing.signals, "publish_max_ms": round(max(ing.pub_ms, default=0), 1), "slice_max_ms": round(max(ing.slice_ms_log, default=0), 1), **hb.summary(), **gc_summary(),
                     "keys_loaded": tree.total_keys(), "expected": a.n}
    if a.attach == "late":
        t = pc(); view.setModel(model); app.processEvents(); view.viewport().repaint()
        res["late_attach_block_ms"] = round((pc() - t) * 1000, 1)
    gc.collect(); res["rss_after_ingest_mb"] = round(rss_mb(), 1)
    res["rss_growth_mb"] = round(rss_mb() - base_rss, 1)
    res["root_rows"] = ad.model.t.nchild(0)
    print("INGEST", json.dumps(res["ingest"]), "growth_mb", res["rss_growth_mb"], flush=True)

    # -------- expand / collapse --------
    if "expand" in scen and a.layout == "tree":
        ex = {}
        for name, path in (("bulk_100k", (b"bulk",)), ("session_big", (b"session",))):
            if not ad.exists(path):
                continue
            rows = ad.children(path)
            exp, col = [], []
            for rep in range(5):
                ad.collapse(path); app.processEvents()
                exp.append(time_call(app, lambda: ad.expand(path), view))
                col.append(time_call(app, lambda: ad.collapse(path), view))
            ex[name] = {"children": rows, "expand_ms": [round(x, 1) for x in exp], "collapse_ms": [round(x, 1) for x in col]}
        sm = (b"app", b"env2")
        if ad.exists(sm):
            ex["small_folder"] = {"children": ad.children(sm), "expand_ms": [round(time_call(app, lambda: ad.expand(sm), view), 1)]}
            ad.collapse(sm)
        res["expand"] = ex
        print("EXPAND", json.dumps(ex), flush=True)

    # -------- scroll --------
    if "scroll" in scen:
        sc = []
        if a.layout == "tree":
            ad.collapse_all(); app.processEvents()
            ad.expand((b"bulk",)); app.processEvents()
            sc.append(frame_run(app, view, 400, 3, "bulk 100k expanded, 3 rows/frame"))
            sc.append(frame_run(app, view, 300, 25, "bulk 100k expanded, 25 rows/frame (fast flick)"))
            sc.append(frame_run(app, view, 200, 2000, "bulk 100k expanded, 2000 rows/frame (scrollbar drag)"))
            ad.collapse((b"bulk",))
            if ad.exists((b"session",)):
                k = ad.children((b"session",))
                t = time_call(app, lambda: ad.expand((b"session",)), view)
                sc.append(frame_run(app, view, 300, 25, f"session folder ({k:,} rows, expand {t:.0f} ms) 25 rows/frame"))
                sc.append(frame_run(app, view, 200, 5000, "session folder 5000 rows/frame (scrollbar drag)"))
                ad.collapse((b"session",))
            sc.append(frame_run(app, view, 300, 3, "collapsed root, 3 rows/frame"))
        else:
            sc.append(frame_run(app, view, 400, 3, f"flat {a.n:,} rows, 3 rows/frame"))
            sc.append(frame_run(app, view, 300, 25, "flat, 25 rows/frame"))
            sc.append(frame_run(app, view, 200, max(1, a.n // 50), "flat, scrollbar drag (n/50 rows/frame)"))
        res["scroll"] = sc
        for s in sc:
            print("SCROLL", json.dumps(s), flush=True)

    # -------- paced 60 Hz run (target fps check) --------
    if "paced" in scen and a.layout == "tree":
        ad.collapse_all(); app.processEvents(); ad.expand((b"bulk",)); app.processEvents()
        res["paced"] = [frame_run(app, view, 360, 25, "paced 60 Hz (16.7 ms), bulk 100k expanded, 25 rows/frame", interval_ms=1000 / 60),
                        frame_run(app, view, 360, 2000, "paced 60 Hz, scrollbar drag 2000 rows/frame", interval_ms=1000 / 60)]
        for s_ in res["paced"]:
            print("PACED", json.dumps(s_), flush=True)

    # -------- refresh state preservation --------
    if "refresh" in scen and a.layout == "tree":
        ad.collapse_all(); app.processEvents()
        for p in ((b"bulk",), (b"cache",), (b"cache", b"region-5"), (b"app",), (b"app", b"env2"), (b"app", b"env2", b"db")):
            ad.expand(p)
        sel_key = ad.leaf_key_at((b"bulk",), 1234)
        ad.select_leaf((b"bulk",), sel_key); app.processEvents(); view.viewport().repaint()
        top0 = ad.top_name()
        exp0 = ad.expanded_paths()
        rss0 = rss_mb()
        tree2 = make_tree("b"); model2 = ad.new_model_for(tree2)
        hb.start(); t0 = pc()
        ing2 = Ingest(a, tree2, model2, a.slice_ms, view.viewport()); st2 = {"d": False}
        ing2.finished.connect(lambda: st2.__setitem__("d", True)); ing2.start()
        peak = [rss0]
        pump(app, until=lambda: (peak.__setitem__(0, max(peak[0], rss_mb())) or st2["d"]), timeout=3 * 3600)
        t_scan = pc() - t0
        t1 = pc()
        old_tree = tree
        if a.view == "flat":
            ad.model.set_tree(tree2)
            ad.model.publish({0})     # announce root rows of the new tree
        else:
            view.setModel(None); app.processEvents(); ad.model = model2; view.setModel(model2)
        tree = tree2
        for p in sorted(exp0, key=len):
            ad.expand(p)
        ok_sel = ad.select_leaf((b"bulk",), sel_key)
        app.processEvents(); view.viewport().repaint()
        t_restore = (pc() - t1) * 1000
        hb.stop()
        res["refresh"] = {"rescan_s": round(t_scan, 2), "swap_restore_ms": round(t_restore, 1),
                          "peak_rss_during_rescan_mb": round(peak[0], 1), "baseline_before_rescan_mb": round(rss0, 1),
                          "expanded_before": len(exp0), "expanded_restored": len(ad.expanded_paths() & exp0),
                          "selection_preserved": bool(ok_sel and ad.selected_key() == sel_key),
                          "top_row_before": top0, "top_row_after": ad.top_name(),
                          "top_row_preserved": top0 == ad.top_name(),
                          **{"rescan_" + k: v for k, v in hb.summary().items()}}
        old_tree.close()
        print("REFRESH", json.dumps(res["refresh"]), flush=True)

    res["load_end"] = os.getloadavg()
    if a.hold:
        pump(app, a.hold)
    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        json.dump(res, open(a.out, "w"), indent=1, default=str)
    tree.close()
    try:
        os.rmdir(tmpdir)
    except OSError:
        pass
    os._exit(0)


if __name__ == "__main__":
    main()
