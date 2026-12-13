"""S2: sync redis-py workers + Qt bridge.  usage:  s2_bench.py TEST [options]
TEST = scan | cancel | blpop | blackhole | pubsub | idle | all
Everything talks to throwaway 127.0.0.1 servers started by fixture.py.
Run with QT_QPA_PLATFORM=offscreen (default here) or a real platform."""
from __future__ import annotations
import argparse, collections, json, os, socket, statistics, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import psutil, redis
from redis import connection as rconn
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QTableView, QHeaderView, QAbstractItemView

from fixture import RedisServer, BlackHole, ConnectHole

pc = time.perf_counter
PROC = psutil.Process()
HIREDIS = rconn.DefaultParser.__name__ == "_HiredisParser"
PARSERS = {"hiredis": rconn.DefaultParser, "python": rconn._RESP2Parser}


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))] if xs else 0.0


def pump(app, secs=0.0, until=None, timeout=600):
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


# ---------------------------------------------------------------- UI probe
class PyModel(QAbstractTableModel):
    """1M-row table with a Python data() callback: every painted cell needs the GIL."""
    def rowCount(self, p=QModelIndex()): return 0 if p.isValid() else 1_000_000
    def columnCount(self, p=QModelIndex()): return 3
    def data(self, i, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole:
            return f"row {i.row():07d} col {i.column()}"
        return None


class UiProbe(QObject):
    """A visible, continuously scrolling QTableView (60 Hz timer) + heartbeat: measures what the
    user would feel while workers run.  frame = setValue + synchronous repaint."""
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.view = QTableView(); self.view.setModel(PyModel())
        self.view.verticalHeader().setDefaultSectionSize(24); self.view.resize(700, 600)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)
        self.view.show(); pump(app, 0.3)
        self.hb = QTimer(self); self.hb.setInterval(5); self.hb.timeout.connect(self._hb)
        self.fr = QTimer(self); self.fr.setInterval(16); self.fr.timeout.connect(self._frame)
        self.reset()

    def reset(self):
        self.gaps = []; self.costs = []; self.ivals = []; self.last_hb = None; self.last_fr = None; self.v = 0

    def start(self):
        self.reset(); self.last_hb = pc(); self.hb.start(); self.fr.start()

    def stop(self):
        self.hb.stop(); self.fr.stop()

    def _hb(self):
        n = pc(); self.gaps.append(max(0.0, n - self.last_hb - 0.005) * 1000); self.last_hb = n

    def _frame(self):
        t0 = pc()
        self.v = (self.v + 7) % 900_000
        self.view.verticalScrollBar().setValue(self.v); self.view.viewport().repaint()
        t1 = pc(); self.costs.append((t1 - t0) * 1000)
        if self.last_fr is not None: self.ivals.append((t0 - self.last_fr) * 1000)
        self.last_fr = t0

    def summary(self):
        c = self.costs[3:] or [0]; iv = self.ivals[3:] or [0]
        return {"hb_max_block_ms": round(max(self.gaps, default=0), 1), "hb_p99_ms": round(pct(self.gaps, .99), 1),
                "hb_gt100": sum(1 for g in self.gaps if g > 100), "frames": len(c),
                "frame_cost_p50": round(statistics.median(c), 2), "frame_cost_p99": round(pct(c, .99), 2),
                "frame_cost_max": round(max(c), 2), "frame_interval_p50": round(statistics.median(iv), 1),
                "frame_interval_p99": round(pct(iv, .99), 1), "frame_interval_max": round(max(iv), 1)}


# ---------------------------------------------------------------- session = bounded executor + client
class Session:
    """One server connection pool + its OWN small executor (isolation unit, FR-CONN-035)."""
    def __init__(self, host, port, name, workers=2, parser="hiredis", socket_timeout=None, connect_timeout=None, **kw):
        self.name = name
        pool = redis.ConnectionPool(host=host, port=port, parser_class=PARSERS[parser], socket_timeout=socket_timeout,
                                    socket_connect_timeout=connect_timeout, health_check_interval=0, **kw)
        self.client = redis.Redis(connection_pool=pool)
        self.ex = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=name)

    def submit(self, fn, *a, **k):
        return self.ex.submit(fn, *a, **k)

    def close(self):
        self.ex.shutdown(wait=False, cancel_futures=True)
        try: self.client.connection_pool.disconnect()
        except Exception: pass


class Bridge(QObject):
    chunk = Signal(object)
    done = Signal(object)


class Token:
    def __init__(self): self.cancelled = False; self.t_cancel = None
    def cancel(self): self.t_cancel = pc(); self.cancelled = True


POST = False
_TBL = bytes.maketrans(b'/', b':')


def scan_job(client, bridge, token, count, stats, min_secs=0.0):
    """Cursor loop; cooperative cancel checked between pages (one SCAN page = one command).
    min_secs > 0: repeat whole scans back-to-back until that much time passed (long enough window for frame stats)."""
    n = 0; scans = 0; t_start = pc()
    while True:
        cur = 0
        while True:
            if token.cancelled:
                stats["stopped_by_cancel"] = True; break
            stats["last_cmd_t"] = pc()
            cur, keys = client.scan(cur, count=count)
            n += len(keys)
            if POST and keys:      # CPU-bound Python in the worker (e.g. pre-splitting keys into path segments)
                keys = [k.translate(_TBL).split(b':') for k in keys]
            if keys:
                bridge.chunk.emit(keys)
            if cur == 0:
                scans += 1; break
        if token.cancelled or pc() - t_start >= min_secs:
            break
    stats["keys"] = n; stats["scans"] = scans; stats["t_end"] = pc()
    bridge.done.emit(stats)


# ---------------------------------------------------------------- tests
def t_scan(app, srv, args):
    """SCAN 1M keys in a worker; UI scrolls at 60 Hz meanwhile.  Matrix: parser x switch interval x COUNT."""
    probe = UiProbe(app)
    out = {"hiredis_installed": HIREDIS, "rows": []}
    probe.start(); pump(app, 4.0); probe.stop(); out["baseline_no_scan"] = probe.summary()
    print("BASELINE", json.dumps(out["baseline_no_scan"]), flush=True)
    configs = [(p, sw, cnt) for p in args.parsers for sw in args.switch for cnt in args.counts]
    for parser, sw, cnt in configs:
        sys.setswitchinterval(sw)
        sess = Session("127.0.0.1", srv.port, "scan", parser=parser)
        bridge = Bridge(); keys_seen = [0]; sink = []
        def on_chunk(ch):
            keys_seen[0] += len(ch); sink.append(len(ch))      # UI slot: cheap bookkeeping only
        bridge.chunk.connect(on_chunk)
        fin = {}
        bridge.done.connect(lambda st: fin.update(st))
        token = Token(); stats = {}
        probe.start(); t0 = pc()
        sess.submit(scan_job, sess.client, bridge, token, cnt, stats, args.min_secs)
        ok = pump(app, until=lambda: "t_end" in fin and keys_seen[0] >= fin["keys"], timeout=300)
        dt = pc() - t0; probe.stop()
        row = {"parser": parser, "switchinterval_ms": sw * 1000, "COUNT": cnt, "scans_of_1M": fin.get("scans"), "keys": keys_seen[0], "seconds": round(dt, 2),
               "keys_per_s": round(keys_seen[0] / dt), "ok": ok, **probe.summary()}
        out["rows"].append(row); print("SCAN", json.dumps(row), flush=True)
        sess.close(); pump(app, 0.5)
    sys.setswitchinterval(0.005)
    return out


def t_gilhog(app, srv, args):
    """Worst case for the GIL: a worker that is 100 % CPU-bound pure Python (e.g. building keys / splitting paths)
    while the UI scrolls.  Shows the convoy effect (every C++->Python callback waits up to switchinterval)."""
    from keygen import key_at
    probe = UiProbe(app); out = {}
    probe.start(); pump(app, 4.0); probe.stop(); out["baseline_no_hog"] = probe.summary()
    print("GILHOG baseline", json.dumps(out["baseline_no_hog"]), flush=True)
    for sw in args.switch:
        sys.setswitchinterval(sw)
        stop = {"v": False}
        def hog():
            i = 0
            while not stop["v"]:
                for _ in range(2000):
                    key_at(i); i += 1
        ths = [threading.Thread(target=hog, daemon=True) for _ in range(args.hogs)]
        for t in ths: t.start()
        pump(app, 0.3); probe.start(); pump(app, 5.0); probe.stop(); stop["v"] = True
        for t in ths: t.join(2)
        r = {"hog_threads": args.hogs, "switchinterval_ms": sw * 1000, **probe.summary()}
        out[f"switch_{sw*1000:g}ms"] = r; print("GILHOG", json.dumps(r), flush=True)
    # alternative: the same CPU-bound loop in a separate worker PROCESS
    import multiprocessing as mp
    ctx = mp.get_context("spawn"); ev = ctx.Event(); pr = ctx.Process(target=_hog_proc, args=(ev,)); pr.start()
    pump(app, 1.0); probe.start(); pump(app, 5.0); probe.stop(); ev.set(); pr.join(5)
    out["worker_process_instead_of_thread"] = probe.summary()
    print("GILHOG process", json.dumps(out["worker_process_instead_of_thread"]), flush=True)
    return out


def _hog_proc(ev):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "s1-key-tree"))
    from keygen import key_at
    i = 0
    while not ev.is_set():
        for _ in range(2000):
            key_at(i); i += 1


def t_cancel(app, srv, args):
    """Cancel latency of a running SCAN: time from cancel() until the worker has sent its last command
    and returned (NFR-PERF-011 budget: 1 s)."""
    probe = UiProbe(app); probe.start()
    rows = []
    for cnt in (1000, 10_000, 100_000):
        lat_cmd, lat_ret = [], []
        for rep in range(args.reps):
            sess = Session("127.0.0.1", srv.port, "cancel")
            bridge = Bridge(); fin = {}
            bridge.chunk.connect(lambda ch: None); bridge.done.connect(lambda st: fin.update(st))
            token = Token(); stats = {}
            sess.submit(scan_job, sess.client, bridge, token, cnt, stats)
            pump(app, 0.15 + 0.07 * (rep % 5))          # cancel at varying points of the scan
            token.cancel()
            pump(app, until=lambda: "t_end" in fin, timeout=30)
            lat_cmd.append((stats["last_cmd_t"] - token.t_cancel) * 1000)   # <= 0: no command after cancel
            lat_ret.append((stats["t_end"] - token.t_cancel) * 1000)
            sess.close()
        rows.append({"COUNT": cnt, "reps": args.reps, "worker_return_ms_p50": round(statistics.median(lat_ret), 1),
                     "worker_return_ms_max": round(max(lat_ret), 1),
                     "commands_after_cancel": sum(1 for x in lat_cmd if x > 0.001),
                     "max_cmd_lag_ms": round(max(lat_cmd), 1)})
        print("CANCEL", json.dumps(rows[-1]), flush=True)
    probe.stop()
    return {"rows": rows, "ui": probe.summary()}


def t_blpop(app, srv, args):
    """Abort a blocking BLPOP by closing the socket from another thread. Variants:
       A pool.disconnect() (shutdown+close from the canceller thread)
       B raw socket.shutdown(SHUT_RDWR) from canceller, worker closes its own socket
       C protocol-level CLIENT UNBLOCK <id> ERROR from a control connection"""
    out = {}
    for variant in ("A_pool_disconnect", "B_sock_shutdown", "C_client_unblock"):
        lat = []; excs = collections.Counter(); hung = 0; leaked = 0; reuse_ok = 0
        for rep in range(args.reps):
            client = srv.client(socket_timeout=None)
            ctl = srv.client()
            conn = client.connection_pool.get_connection()
            conn.connect()
            cid = None
            res = {}
            def worker():
                try:
                    conn.send_command("CLIENT", "ID"); cid_box.append(conn.read_response())
                    conn.send_command("BLPOP", "s2:never", 0)
                    res["r"] = conn.read_response()
                except BaseException as e:
                    res["exc"] = type(e).__name__
                res["t_end"] = pc()
            cid_box = []
            th = threading.Thread(target=worker, daemon=True); th.start()
            while not cid_box: time.sleep(0.001)
            time.sleep(0.05 + 0.01 * (rep % 5))
            t0 = pc()
            if variant == "A_pool_disconnect":
                client.connection_pool.disconnect()
            elif variant == "B_sock_shutdown":
                try: conn._sock.shutdown(socket.SHUT_RDWR)
                except OSError: pass
            else:
                ctl.execute_command("CLIENT", "UNBLOCK", cid_box[0], "ERROR")
            th.join(5)
            if th.is_alive():
                hung += 1; client.connection_pool.disconnect(); th.join(2)
            else:
                lat.append((res["t_end"] - t0) * 1000)
                excs[res.get("exc", "none:" + repr(res.get("r"))[:20])] += 1
            try: conn.disconnect()
            except Exception: pass
            client.connection_pool.release(conn)
            # server side: is the blocked client gone?  and is the client object reusable?
            time.sleep(0.02)
            if any(b"cmd=blpop" in x for x in ctl.execute_command("CLIENT", "LIST").splitlines()):
                leaked += 1
            try:
                if client.ping(): reuse_ok += 1
            except Exception:
                pass
            client.connection_pool.disconnect(); ctl.connection_pool.disconnect()
        out[variant] = {"reps": args.reps, "abort_latency_ms_p50": round(statistics.median(lat), 2) if lat else None,
                        "abort_latency_ms_max": round(max(lat), 2) if lat else None, "hung": hung,
                        "exceptions": dict(excs), "server_still_blocked": leaked, "client_reusable_after": reuse_ok}
        print("BLPOP", variant, json.dumps(out[variant]), flush=True)
    return out


def t_blackhole(app, srv, args):
    """Session A -> black hole (accepts, never answers) or hung connect; session B -> healthy Redis."""
    out = {}
    probe = UiProbe(app)
    def b_latency(label, shared_pool=None, n=150):
        """RTT of PING on session B submitted through its executor and delivered to the UI by a signal."""
        B = Session("127.0.0.1", srv.port, "B", workers=2)
        br = Bridge(); got = {}
        br.done.connect(lambda x: got.__setitem__(x[0], pc() - x[1]))
        lats = []; probe.start()
        for i in range(n):
            t0 = pc()
            def job(i=i, t0=t0):
                B.client.ping(); br.done.emit((i, t0))
            (shared_pool or B.ex).submit(job)
            pump(app, until=lambda: i in got, timeout=5)
            lats.append(got[i] * 1000 if i in got else 5000.0)
            pump(app, 0.01)
        probe.stop(); B.close()
        r = {"pings": n, "rtt_ms_p50": round(statistics.median(lats), 2), "rtt_ms_p99": round(pct(lats, .99), 2),
             "rtt_ms_max": round(max(lats), 2), "timeouts": sum(1 for x in lats if x >= 5000), **probe.summary()}
        print("BLACKHOLE", label, json.dumps(r), flush=True); return r
    out["control_no_blackhole"] = b_latency("control")

    bh = BlackHole()
    A = Session("127.0.0.1", bh.port, "A", workers=2, socket_timeout=None)       # worst case: no timeout at all
    futs = [A.submit(A.client.ping) for _ in range(4)]                            # both A workers now hang in recv()
    pump(app, 0.5)
    out["A_hung_per_session_executors"] = b_latency("B while A black-holed (separate executors)")
    out["A_workers_still_blocked"] = sum(1 for f in futs if not f.done())
    # anti-pattern: ONE shared pool of 4 for all sessions
    shared = ThreadPoolExecutor(max_workers=4, thread_name_prefix="shared")
    sh_futs = [shared.submit(A.client.ping) for _ in range(4)]
    pump(app, 0.3)
    out["ANTIPATTERN_shared_pool_of_4"] = b_latency("B through a shared 4-thread pool exhausted by A", shared_pool=shared, n=5)
    # abort A from outside (what Session.close() does): hung workers must come back
    A.ex.shutdown(wait=False, cancel_futures=True)      # what Session.close() does: drop queued jobs first
    t0 = pc(); A.client.connection_pool.disconnect()
    pump(app, until=lambda: all(f.done() for f in futs + sh_futs), timeout=10)
    out["A_abort_by_disconnect_ms"] = round((pc() - t0) * 1000, 1)
    out["A_abort_exceptions"] = collections.Counter('Cancelled(queued, never started)' if f.cancelled() else type(f.exception()).__name__ for f in futs + sh_futs if f.done()).most_common()
    A.close(); shared.shutdown(wait=False); bh.close()

    # connect hang + connect/read timeouts
    ch = ConnectHole()
    for to in (2.0,):
        S = Session("127.0.0.1", ch.port, "C", workers=1, socket_timeout=to, connect_timeout=to)
        t0 = pc(); f = S.submit(S.client.ping)
        b = b_latency(f"B while A connect hangs (connect_timeout={to}s)", n=60)
        pump(app, until=f.done, timeout=10)
        out[f"connect_hang_timeout_{to}s"] = {"A_failed_after_s": round(pc() - t0, 2), "A_exc": type(f.exception()).__name__ if f.done() and f.exception() else None, "B": b}
        S.close()
    ch.close()
    bh = BlackHole()
    S = Session("127.0.0.1", bh.port, "D", workers=1, socket_timeout=2.0, connect_timeout=2.0)
    t0 = pc(); f = S.submit(S.client.ping); pump(app, until=f.done, timeout=10)
    out["blackhole_read_timeout_2s"] = {"A_failed_after_s": round(pc() - t0, 2), "A_exc": type(f.exception()).__name__ if f.exception() else None}
    S.close(); bh.close()
    return out


def t_pubsub(app, srv, args):
    """Subscriber worker drains a 10k msg/s flood into a bounded buffer; UI drains at 30 Hz; drop counter."""
    rate = args.rate; secs = args.secs; CAP = args.cap; PER_TICK = args.per_tick
    pub = subprocess.Popen([sys.executable, "-I", os.path.join(os.path.dirname(__file__), "publisher.py"), str(srv.port), str(rate), str(secs)],
                           stdout=subprocess.PIPE, text=True)
    sess = Session("127.0.0.1", srv.port, "sub", workers=1)
    ps = sess.client.pubsub(ignore_subscribe_messages=True); ps.subscribe(b"s2:flood")
    buf = collections.deque(); st = {"recv": 0, "dropped": 0, "stop": False}
    def sub_loop():
        while not st["stop"]:
            m = ps.get_message(timeout=0.2)
            if m is None: continue
            st["recv"] += 1
            if len(buf) >= CAP: st["dropped"] += 1       # drop NEWEST, count it (FR-PUB-005); UI shows the counter
            else: buf.append(m["data"])
    th = threading.Thread(target=sub_loop, daemon=True); th.start()
    probe = UiProbe(app); shown = {"n": 0, "ticks": 0, "max_tick_drain_ms": 0.0}
    log = collections.deque(maxlen=100_000)
    def drain():
        t0 = pc(); k = 0
        while buf and k < PER_TICK:
            log.append(buf.popleft()); k += 1
        shown["n"] += k; shown["ticks"] += 1
        shown["max_tick_drain_ms"] = max(shown["max_tick_drain_ms"], (pc() - t0) * 1000)
    tm = QTimer(); tm.setInterval(33); tm.timeout.connect(drain); tm.start()
    cpu0 = PROC.cpu_times(); w0 = pc(); probe.start()
    pump(app, secs + 1.5)
    probe.stop(); tm.stop()
    pump(app, until=lambda: not buf, timeout=5)
    cpu1 = PROC.cpu_times(); wall = pc() - w0
    st["stop"] = True; th.join(2)
    out_p = pub.communicate(timeout=10)[0].strip()
    published = json.loads(out_p)["published"] if out_p else None
    r = {"cap": CAP, "per_tick": PER_TICK, "target_rate": rate, "secs": secs, "published": published, "worker_received": st["recv"], "delivered_to_ui": shown["n"],
         "dropped": st["dropped"], "accounting_ok": st["recv"] == shown["n"] + st["dropped"] + len(buf),
         "buffer_left": len(buf), "ui_ticks": shown["ticks"], "max_drain_per_tick_ms": round(shown["max_tick_drain_ms"], 2),
         "process_cpu_pct": round(((cpu1.user + cpu1.system) - (cpu0.user + cpu0.system)) / wall * 100, 1), **probe.summary()}
    print("PUBSUB", json.dumps(r), flush=True)
    sess.close()
    return r


def t_idle(app, srv, args):
    """N idle sessions (connected, 2 idle executor threads each, health PING every 15 s) for 60 s: average process CPU."""
    out = {}
    for nsess, ui_timer in ((3, False), (3, True), (10, False)):
        sessions = [Session("127.0.0.1", srv.port, f"idle{i}", workers=2) for i in range(nsess)]
        for s in sessions:
            s.submit(s.client.ping).result(5); s.submit(s.client.ping).result(5)    # spin up both threads
        stop = {"v": False}
        def health():
            while not stop["v"]:
                for _ in range(150):                          # 15 s in 0.1 s steps so stop is prompt
                    if stop["v"]: return
                    time.sleep(0.1)
                for s in sessions:
                    try: s.client.ping()
                    except Exception: pass
        ht = threading.Thread(target=health, daemon=True); ht.start()
        lab = QTimer(); lab.setInterval(1000); lab.timeout.connect(lambda: None)
        if ui_timer: lab.start()
        pump(app, 3.0)
        cpu0 = PROC.cpu_times(); w0 = pc(); n_thr0 = PROC.num_threads()
        pump(app, args.idle_secs)
        cpu1 = PROC.cpu_times(); wall = pc() - w0
        pct_ = ((cpu1.user + cpu1.system) - (cpu0.user + cpu0.system)) / wall * 100
        key = f"{nsess}_sessions{'_with_1Hz_ui_timer' if ui_timer else ''}"
        out[key] = {"secs": round(wall, 1), "avg_cpu_pct_of_one_core": round(pct_, 2), "threads": n_thr0, "load_avg": os.getloadavg()[0]}
        print("IDLE", key, json.dumps(out[key]), flush=True)
        stop["v"] = True; lab.stop()
        for s in sessions: s.close()
        pump(app, 0.5)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("test", choices=["scan", "gilhog", "cancel", "blpop", "blackhole", "pubsub", "idle"])
    ap.add_argument("--keys", type=int, default=1_000_000)
    ap.add_argument("--parsers", nargs="+", default=["hiredis", "python"])
    ap.add_argument("--switch", nargs="+", type=float, default=[0.005, 0.001, 0.0002])
    ap.add_argument("--counts", nargs="+", type=int, default=[10_000])
    ap.add_argument("--reps", type=int, default=30); ap.add_argument("--post", action="store_true", help="worker does CPU-bound Python per key (GIL stress)"); ap.add_argument("--cap", type=int, default=50_000); ap.add_argument("--per-tick", type=int, default=1500); ap.add_argument("--hogs", type=int, default=1); ap.add_argument("--min-secs", type=float, default=6.0)
    ap.add_argument("--rate", type=int, default=10_000); ap.add_argument("--secs", type=int, default=20)
    ap.add_argument("--idle-secs", type=int, default=60)
    ap.add_argument("--out")
    a = ap.parse_args()
    global POST
    POST = a.post
    app = QApplication(sys.argv)
    srv = RedisServer()
    res = {"test": a.test, "platform": os.environ["QT_QPA_PLATFORM"], "redis": srv.client().info("server")["redis_version"],
           "redis_py": redis.__version__, "hiredis_installed": HIREDIS, "load_start": os.getloadavg()}
    try:
        if a.test in ("scan", "cancel", "gilhog_no"):
            srv.fill(a.keys); res["dbsize"] = srv.client().dbsize()
        res["result"] = globals()["t_" + a.test](app, srv, a)
    finally:
        srv.stop()
    res["load_end"] = os.getloadavg()
    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        json.dump(res, open(a.out, "w"), indent=1, default=str)
    os._exit(0)


if __name__ == "__main__":
    main()
