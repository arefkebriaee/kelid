"""S5 on the real desktop session backend (GNOME Keyring via Secret Service).
Stores ONLY entries named service='kelid-spike-s5', user='...-<uuid>' and deletes every one of them.
Never lists or reads other entries. Does NOT lock the user's keyring.
Usage: python s5_desktop.py"""
import json, os, statistics, sys, threading, time, uuid

import keyring
import keyring.errors
import secretstorage

SERVICE = "kelid-spike-s5"
created = []
out = {"env": {"DBUS_SESSION_BUS_ADDRESS": os.environ.get("DBUS_SESSION_BUS_ADDRESS"), "XDG_CURRENT_DESKTOP": os.environ.get("XDG_CURRENT_DESKTOP")}}
kr = keyring.get_keyring()
out["backend"] = f"{type(kr).__module__}.{type(kr).__name__}"
out["backend_priority"] = kr.priority if not callable(kr.priority) else None
out["backend_chain"] = [type(b).__name__ for b in getattr(kr, "backends", [])]


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def stats(xs):
    return {"n": len(xs), "min_ms": round(min(xs) * 1e3, 2), "median_ms": round(statistics.median(xs) * 1e3, 2), "p95_ms": round(pct(xs, 95) * 1e3, 2), "max_ms": round(max(xs) * 1e3, 2)}


def in_worker(fn, timeout=30):
    """Run fn in a worker thread like the app must (Rule 1 of section 1.4); return (result, seconds)."""
    box = {}
    def run():
        t = time.perf_counter()
        try:
            box["r"] = fn()
        except Exception as e:
            box["e"] = e
        box["t"] = time.perf_counter() - t
    th = threading.Thread(target=run, daemon=True)
    th.start(); th.join(timeout)
    if th.is_alive():
        raise TimeoutError("worker still blocked after %ss" % timeout)
    if "e" in box:
        raise box["e"]
    return box["r"], box["t"]


try:
    # 0) locked state of the default collection (read-only property; no unlock attempted, no entries read)
    try:
        conn = secretstorage.dbus_init()
        col = secretstorage.get_default_collection(conn)
        out["default_collection_locked_before"] = col.is_locked()
        out["default_collection_label"] = col.get_label() if not col.is_locked() else "(locked: label not read)"
        conn.close()
    except Exception as e:
        out["collection_probe_error"] = f"{type(e).__name__}: {e}"

    # 1) correctness: store/read/delete incl. unicode, empty, long, NUL
    cases = {"ascii": "hunter2", "persian_digits_and_letters": "پسورد-۱۲۳ ‌", "long_4096": "x" * 4096, "empty": "", "with_NUL": "a\x00b", "with_newline_and_quote": "a\nb'\"c", "bidi_control": "a‮b"}
    corr = {}
    for name, pw in cases.items():
        user = f"{name}-{uuid.uuid4().hex[:10]}"
        r = {}
        try:
            in_worker(lambda: keyring.set_password(SERVICE, user, pw)); created.append(user); r["set"] = "ok"
            got, _ = in_worker(lambda: keyring.get_password(SERVICE, user))
            r["get_exact"] = (got == pw)
            if got != pw:
                r["got_repr"] = repr(got)[:60]
            in_worker(lambda: keyring.delete_password(SERVICE, user)); created.remove(user); r["delete"] = "ok"
            got2, _ = in_worker(lambda: keyring.get_password(SERVICE, user))
            r["gone_after_delete"] = got2 is None
        except Exception as e:
            r["error"] = f"{type(e).__module__}.{type(e).__name__}: {str(e)[:100]}"
        corr[name] = r
    out["correctness"] = corr

    # 2) overwrite + delete-missing semantics
    user = "sem-" + uuid.uuid4().hex[:10]
    sem = {}
    in_worker(lambda: keyring.set_password(SERVICE, user, "one")); created.append(user)
    in_worker(lambda: keyring.set_password(SERVICE, user, "two"))
    sem["overwrite_reads_new"] = in_worker(lambda: keyring.get_password(SERVICE, user))[0] == "two"
    in_worker(lambda: keyring.delete_password(SERVICE, user)); created.remove(user)
    try:
        in_worker(lambda: keyring.delete_password(SERVICE, user)); sem["delete_missing"] = "no exception"
    except Exception as e:
        sem["delete_missing"] = f"{type(e).__module__}.{type(e).__name__}"
    sem["get_missing"] = repr(in_worker(lambda: keyring.get_password(SERVICE, user))[0])
    out["semantics"] = sem

    # 3) latency from a worker thread (first call = cold, includes D-Bus connect + session negotiation)
    user = "lat-" + uuid.uuid4().hex[:10]
    out_lat = {}
    _, t_cold = in_worker(lambda: keyring.set_password(SERVICE, user, "latency")); created.append(user)
    out_lat["cold_first_set_ms"] = round(t_cold * 1e3, 2)
    N = 40
    sets, gets = [], []
    for i in range(N):
        sets.append(in_worker(lambda: keyring.set_password(SERVICE, user, f"v{i}"))[1])
        gets.append(in_worker(lambda: keyring.get_password(SERVICE, user))[1])
    out_lat["set_warm"] = stats(sets); out_lat["get_warm"] = stats(gets)
    dels = []
    in_worker(lambda: keyring.delete_password(SERVICE, user)); created.remove(user)
    for i in range(N):  # full cycle cost per profile save: set + get + delete on fresh names
        u = f"cyc-{i}-{uuid.uuid4().hex[:8]}"
        t = time.perf_counter()
        in_worker(lambda: keyring.set_password(SERVICE, u, "x")); created.append(u)
        in_worker(lambda: keyring.get_password(SERVICE, u))
        in_worker(lambda: keyring.delete_password(SERVICE, u)); created.remove(u)
        dels.append(time.perf_counter() - t)
    out_lat["set_get_delete_cycle"] = stats(dels)
    out["latency_worker_thread"] = out_lat

    # 4) does a keyring call in a worker stall the main thread? (GIL/blocking proxy: tick lag of a 5 ms main-thread loop)
    lag = []
    done = threading.Event()
    def worker():
        for i in range(30):
            u = f"stall-{i}-{uuid.uuid4().hex[:8]}"
            keyring.set_password(SERVICE, u, "x"); created.append(u)
            keyring.get_password(SERVICE, u)
            keyring.delete_password(SERVICE, u); created.remove(u)
        done.set()
    th = threading.Thread(target=worker, daemon=True); th.start()
    last = time.perf_counter()
    while not done.is_set():
        time.sleep(0.005)
        now = time.perf_counter(); lag.append(now - last - 0.005); last = now
    th.join()
    out["main_thread_tick_lag_during_worker_keyring_ms"] = {"ticks": len(lag), "median": round(statistics.median(lag) * 1e3, 3), "p99": round(pct(lag, 99) * 1e3, 3), "max": round(max(lag) * 1e3, 3)}

    # 5) 4 parallel workers (several sessions connecting at once), 3 rounds, with and without a process-wide lock
    def par(k, errs, lock=None):
        try:
            for i in range(10):
                u = f"par{k}-{i}-{uuid.uuid4().hex[:8]}"
                def cyc():
                    keyring.set_password(SERVICE, u, "x"); created.append(u)
                    assert keyring.get_password(SERVICE, u) == "x"
                    keyring.delete_password(SERVICE, u); created.remove(u)
                if lock:
                    with lock:
                        cyc()
                else:
                    cyc()
        except Exception as e:
            errs.append(f"{type(e).__name__}: {e}")
    rounds = {}
    for label, use_lock in (("unlocked", False), ("serialized_by_lock", True)):
        walls = []
        errs = []
        lock = threading.Lock() if use_lock else None
        for r in range(3):
            t = time.perf_counter()
            ths = [threading.Thread(target=par, args=(k, errs, lock)) for k in range(4)]
            [x.start() for x in ths]; [x.join(120) for x in ths]
            walls.append(round(time.perf_counter() - t, 2))
        rounds[label] = {"wall_s_per_round_for_40_cycles": walls, "errors": errs}
    out["parallel_4threads_x10_cycles"] = rounds
finally:
    left = []
    for u in list(created):
        try:
            keyring.delete_password(SERVICE, u)
        except Exception as e:
            left.append((u, repr(e)))
    out["cleanup_leftovers"] = left
    # final verification that none of ours remain (reads only our own names)
    try:  # attribute search restricted to OUR service name; returns nothing about other entries
        c2 = secretstorage.dbus_init()
        out["items_remaining_for_service_kelid-spike-s5"] = len(list(secretstorage.search_items(c2, {"service": SERVICE})))
        c2.close()
    except Exception as e:
        out["verify_error"] = repr(e)
print(json.dumps(out, indent=1, ensure_ascii=True))
os.makedirs(os.path.join(os.path.dirname(__file__), "results"), exist_ok=True)
json.dump(out, open(os.path.join(os.path.dirname(__file__), "results", "desktop.json"), "w"), indent=1)
