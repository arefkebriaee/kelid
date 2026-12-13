"""Child process for S5 scenarios. Prints ONE JSON line. Never touches entries it did not create.
Usage: python s5_child.py <probe|roundtrip>
Everything uses service 'kelid-spike-s5' and a unique random username; every entry created is deleted."""
import json, sys, time, uuid, threading

SERVICE = "kelid-spike-s5"
if "--probe" in sys.argv:   # exercise the design sketch instead of the raw calls
    import pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    import time as _t
    from secret_probe import probe
    t = _t.perf_counter()
    r = probe(timeout=5.0)
    print(json.dumps({"probe_status": r.status.value, "backend": r.backend, "detail": r.detail, "seconds": round(_t.perf_counter() - t, 2)}))
    sys.exit(0)
t_import = time.perf_counter()
import keyring
import keyring.errors
res = {"import_s": round(time.perf_counter() - t_import, 3)}


def exc(e):
    return {"type": f"{type(e).__module__}.{type(e).__name__}", "mro": [c.__name__ for c in type(e).__mro__[:5]], "msg": str(e)[:200]}


t0 = time.perf_counter()
try:
    kr = keyring.get_keyring()
    res["get_keyring"] = f"{type(kr).__module__}.{type(kr).__name__}"
    res["priority"] = getattr(kr, "priority", None) if not callable(getattr(kr, "priority", None)) else None
    if hasattr(kr, "backends"):
        res["chainer_backends"] = [f"{type(b).__name__}" for b in kr.backends]
except Exception as e:  # get_keyring itself may raise
    res["get_keyring_exc"] = exc(e)
res["get_keyring_s"] = round(time.perf_counter() - t0, 3)

user = "probe-" + uuid.uuid4().hex[:12]
steps = {}
created = False
try:
    for name, fn in (("set", lambda: keyring.set_password(SERVICE, user, "pاسورد-۱۲۳")),
                     ("get", lambda: keyring.get_password(SERVICE, user)),
                     ("delete", lambda: keyring.delete_password(SERVICE, user))):
        t = time.perf_counter()
        try:
            r = fn()
            steps[name] = {"ok": True, "s": round(time.perf_counter() - t, 4), "value_matches": (r == "pاسورد-۱۲۳") if name == "get" else None}
            if name == "set":
                created = True
            if name == "delete":
                created = False
        except Exception as e:
            steps[name] = {"ok": False, "s": round(time.perf_counter() - t, 4), "exc": exc(e)}
            break
finally:
    if created:  # cleanup of our own entry only
        try:
            keyring.delete_password(SERVICE, user)
            steps["cleanup"] = "deleted"
        except Exception as e:
            steps["cleanup"] = "FAILED " + repr(e)
    # verify it is gone (best effort)
    try:
        steps["gone_after"] = keyring.get_password(SERVICE, user) is None
    except Exception as e:
        steps["gone_after"] = "n/a: " + type(e).__name__
res["steps"] = steps
print(json.dumps(res, ensure_ascii=True))
