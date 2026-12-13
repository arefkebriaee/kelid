"""S5: behaviour of `keyring` when there is NO usable backend, or the backend is wedged, simulated in
isolated subprocesses with hard timeouts. Nothing here touches the user's real D-Bus session or keyring:
every scenario runs with its own HOME/XDG dirs; scenarios with a private D-Bus use dbus-run-session and
have DISPLAY/WAYLAND_DISPLAY removed so no prompt window can ever appear on the owner's screen.
Usage: python s5_nobackend.py [scenario ...]   (default: all)"""
import json, os, pathlib, shutil, socket, subprocess, sys, tempfile, threading, time

HERE = pathlib.Path(__file__).parent
PY = sys.executable
CHILD = str(HERE / "s5_child.py")
ARGS = [a for a in sys.argv[1:] if a.startswith("--")]
CARGS = " ".join(ARGS)
TIMEOUT = 45
PATH = os.environ["PATH"]


def run(cmd, env, timeout=TIMEOUT, cwd=None):
    t = time.perf_counter()
    try:
        p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        el = time.perf_counter() - t
        line = [l for l in p.stdout.splitlines() if l.startswith("{")]
        try:
            res = json.loads(line[-1]) if line else None
        except Exception:
            res = None
        return {"outcome": "exited", "rc": p.returncode, "seconds": round(el, 2), "result": res, "stderr_tail": p.stderr.strip().splitlines()[-4:], "stdout_tail": None if res else p.stdout.strip().splitlines()[-4:]}
    except subprocess.TimeoutExpired as e:
        return {"outcome": "HANG (killed by timeout)", "seconds": round(time.perf_counter() - t, 2), "timeout_s": timeout}


def sandbox_env(tmp, extra=None, keep_dbus=False):
    env = {"PATH": PATH, "HOME": tmp, "XDG_DATA_HOME": f"{tmp}/data", "XDG_CONFIG_HOME": f"{tmp}/config", "XDG_CACHE_HOME": f"{tmp}/cache",
           "XDG_DATA_DIRS": "/usr/local/share:/usr/share", "LANG": "C.UTF-8"}
    if extra:
        env.update(extra)
    return env


def scen_container_env(tmp):  # env -i style: nothing from a desktop session
    return run([PY, CHILD, *ARGS], sandbox_env(tmp))


def scen_dbus_unset_but_runtime_dir_set(tmp):
    rt = f"{tmp}/run"; os.makedirs(rt, mode=0o700)
    return run([PY, CHILD, *ARGS], sandbox_env(tmp, {"XDG_RUNTIME_DIR": rt}))


def scen_dbus_invalid_path(tmp):
    return run([PY, CHILD, *ARGS], sandbox_env(tmp, {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent/bus"}))


def scen_dbus_garbage_address(tmp):
    return run([PY, CHILD, *ARGS], sandbox_env(tmp, {"DBUS_SESSION_BUS_ADDRESS": "this is not an address"}))


def scen_dbus_stale_socket(tmp):  # socket file exists, nobody listening -> ECONNREFUSED
    p = f"{tmp}/stale.sock"
    s = socket.socket(socket.AF_UNIX); s.bind(p)  # bound, never listen()
    try:
        return run([PY, CHILD, *ARGS], sandbox_env(tmp, {"DBUS_SESSION_BUS_ADDRESS": f"unix:path={p}"}))
    finally:
        s.close()


def scen_dbus_wedged_daemon(tmp):  # accepts the connection then never answers: the dangerous case
    p = f"{tmp}/wedged.sock"
    srv = socket.socket(socket.AF_UNIX); srv.bind(p); srv.listen(5)
    conns = []
    stop = threading.Event()
    def acc():
        srv.settimeout(0.5)
        while not stop.is_set():
            try:
                conns.append(srv.accept()[0])
            except Exception:
                pass
    th = threading.Thread(target=acc, daemon=True); th.start()
    try:
        return run([PY, CHILD, *ARGS], sandbox_env(tmp, {"DBUS_SESSION_BUS_ADDRESS": f"unix:path={p}"}), timeout=20)
    finally:
        stop.set(); th.join(); srv.close()


def scen_fail_backend_explicit(tmp):
    return run([PY, CHILD, *ARGS], sandbox_env(tmp, {"PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring"}))


def scen_null_backend_explicit(tmp):  # shows why the app must pin backends: null silently discards
    return run([PY, CHILD, *ARGS], sandbox_env(tmp, {"PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring"}))


BUSLESS_CONF = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:tmpdir={tmp}</listen>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>"""


def scen_dbus_up_no_secret_service(tmp):  # a session bus exists, but nothing owns/activates org.freedesktop.secrets
    conf = f"{tmp}/bus.conf"; open(conf, "w").write(BUSLESS_CONF.format(tmp=tmp))
    return run(["dbus-run-session", f"--config-file={conf}", "--", PY, CHILD, *ARGS], sandbox_env(tmp, {"XDG_RUNTIME_DIR": os.makedirs(f'{tmp}/run', mode=0o700, exist_ok=True) or f"{tmp}/run"}))


def scen_gnome_keyring_locked_no_prompt_ui(tmp):
    """Private session bus; org.freedesktop.secrets is D-Bus-activated -> a FRESH gnome-keyring-daemon with
    no login keyring, never unlocked, and no display for the prompter (what a headless server or a CI
    container with gnome-keyring installed looks like). Does NOT touch the owner's daemon (own XDG_RUNTIME_DIR)."""
    rt = f"{tmp}/run"; os.makedirs(rt, mode=0o700)
    return run(["dbus-run-session", "--", PY, CHILD, *ARGS], sandbox_env(tmp, {"XDG_RUNTIME_DIR": rt}), timeout=60)


def scen_gnome_keyring_unlocked_via_stdin(tmp):
    """The documented headless recipe: pipe a password to `gnome-keyring-daemon --unlock`, then use the
    Secret Service. Proves a container/CI path exists where the keychain works without a desktop."""
    rt = f"{tmp}/run"; os.makedirs(rt, mode=0o700)
    sh = f"echo -n 'test-only-pass' | gnome-keyring-daemon --daemonize --unlock --components=secrets >/dev/null 2>&1; exec {PY} {CHILD} {CARGS}"
    return run(["dbus-run-session", "--", "bash", "-c", sh], sandbox_env(tmp, {"XDG_RUNTIME_DIR": rt}), timeout=60)


def reap(tmp):
    """Kill only processes that carry THIS scenario's temp dir in their environment (our private daemons)."""
    import signal
    me = os.getpid()
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == me:
            continue
        try:
            env = open(f"/proc/{d}/environ", "rb").read()
            if tmp.encode() in env:
                os.kill(int(d), signal.SIGTERM)
        except Exception:
            pass


def scen_gnome_keyring_wedged_sigstop(tmp):
    """Unlocked private daemon works, then is SIGSTOPped (frozen service: the realistic 'hang' risk,
    e.g. a daemon blocked on a prompt or disk). Shows what the app sees: a call that never returns."""
    rt = f"{tmp}/run"; os.makedirs(rt, mode=0o700)
    sh = (f"echo -n 'test-only-pass' | gnome-keyring-daemon --foreground --unlock --components=secrets >/dev/null 2>&1 & KPID=$!\n"
          f"sleep 1.5\n"
          f"echo BASELINE; {PY} {CHILD} {CARGS} | tail -1 | cut -c1-400\n"
          f"kill -STOP $KPID; sleep 0.3\n"
          f"echo FROZEN; timeout 12 {PY} {CHILD} {CARGS} | tail -1 | cut -c1-400; echo EXIT=${{PIPESTATUS[0]}}\n"
          f"kill -CONT $KPID; kill $KPID\n")
    t = time.perf_counter()
    p = subprocess.run(["dbus-run-session", "--", "bash", "-c", sh], env=sandbox_env(tmp, {"XDG_RUNTIME_DIR": rt}), capture_output=True, text=True, timeout=90)
    return {"outcome": "exited", "seconds": round(time.perf_counter() - t, 2), "stdout": p.stdout.strip().splitlines()[-8:], "stderr_tail": p.stderr.strip().splitlines()[-3:]}


SCEN = {k[len("scen_"):]: v for k, v in list(globals().items()) if k.startswith("scen_")}

if __name__ == "__main__":
    want = [a for a in sys.argv[1:] if not a.startswith("--")] or list(SCEN)
    results = {}
    for name in want:
        tmp = tempfile.mkdtemp(prefix="kelid-s5-")
        try:
            results[name] = SCEN[name](tmp)
        finally:
            # make sure no private daemons outlive the scenario
            reap(tmp)
            shutil.rmtree(tmp, ignore_errors=True)
        r = results[name]
        if ARGS:
            rr = r.get("result") or r.get("stdout") or r
            print(f"{name:42s} {r['outcome']:26s} {r['seconds']:6}s  {rr if not isinstance(rr, dict) else {k: rr[k] for k in ('probe_status', 'backend', 'detail', 'seconds') if k in rr}}")
            continue
        steps = (r.get("result") or {}).get("steps")
        brief = {k: (v.get("exc", {}).get("type") if isinstance(v, dict) and not v.get("ok") else ("ok" if isinstance(v, dict) else v)) for k, v in (steps or {}).items()}
        print(f"{name:42s} {r['outcome']:26s} {r['seconds']:6}s  backend={((r.get('result') or {}).get('get_keyring') or '-')}  steps={brief}")
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / ("nobackend_probe.json" if ARGS else "nobackend.json")).write_text(json.dumps(results, indent=1))
