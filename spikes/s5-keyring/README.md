# S5: `keyring` on Ubuntu, desktop and headless (THROWAWAY spike)

Feeds: ADR-0004 (credential storage), NFR-SEC-001, NFR-SEC-002, task T1.2 (profile storage).
Run on: Ubuntu 24.04, GNOME session on Wayland, `keyring` 25.7.0 + `SecretStorage` 3.5.0 + `jeepney` 0.9.0 (pure Python, no libsecret binary needed), 2026-12-12.
Another agent was running CPU-heavy work (load average 5 to 7), so latency tails below are pessimistic.

## Question

Does `keyring` store/read/delete reliably on the desktop session backend, from a worker thread, and is the **no-backend** case a clean, detectable
error rather than a hang? What should the app do on the no-backend (and locked/wedged) path so that NFR-SEC-002 holds ("never fall back silently to plaintext")?

## Safety and method

* Real session: only entries `service="kelid-spike-s5"`, user `<case>-<uuid>`, all deleted in `finally`; final check by attribute search restricted to our service name returned **0** remaining. No other entry was listed or read.
  I only read the `Locked` property of the default collection (it was **unlocked**). The owner's keyring was **not locked** and the owner's daemon (pid 3914) was untouched.
* No-backend and locked/wedged cases run in **isolated subprocesses** with their own HOME/XDG dirs, hard timeouts, and (where a private D-Bus and a private `gnome-keyring-daemon` are used)
  no `DISPLAY`/`WAYLAND_DISPLAY`, so no prompt window can reach the owner's screen. Private daemons are reaped by environment match after each scenario.
* Scripts: `s5_desktop.py` (real session), `s5_nobackend.py` (all other scenarios; add `--probe` to run the design sketch `secret_probe.py` instead of raw calls), `s5_child.py`, `test_s5.py` (21 checks, ~14 s). Results in `results/`.

## Results against the plan's S5 criteria

| Criterion | Verdict | Evidence |
|---|---|---|
| Store/read/delete on GNOME session (Secret Service) | **PASS** | Backend `keyring.backends.SecretService.Keyring` (priority 5). Exact round trip for ASCII, Persian letters+digits+ZWNJ, 4096 chars, empty string, a string with NUL, newline and quotes, a bidi control (U+202E). Overwrite returns the new value; `get_password` of a missing entry returns `None`; `delete_password` of a missing entry raises `keyring.errors.PasswordDeleteError` (app must catch it) |
| Call latency from a worker | **PASS (with a tail warning)** | Worker thread, warm: `get` median 13.6 ms (p95 17 ms); `set` median 68 ms here (28 ms min, p95 254 ms under load); full set+get+delete cycle median 53 ms, p95 57 ms. Cold first call 75 ms. `keyring` opens a new D-Bus connection per call (no persistent connection). Main-thread 5 ms tick lag while a worker did 30 keyring cycles: median 0.07 ms, p99 3.2 ms, max 4.6 ms (no UI stall from the call itself). **Tail risk**: 4 threads x 10 cycles took 2 s in some rounds and 11 to 23 s in others, with or without a process-wide lock, under machine load (disk/daemon contention suspected, not isolated). Budget: assume 50 ms typical, seconds worst case; never on the UI thread (already rule 1 of 1.4) |
| No D-Bus / no backend is a clean, detectable error, not a hang | **PASS** | 8 scenarios (below): all return in 0.1 to 1.2 s with `keyring.errors.NoKeyringError` (a `KeyringError`, `RuntimeError`); `keyring.get_keyring()` itself never raises, it returns `keyring.backends.fail.Keyring` |
| Locked-keyring prompt does not freeze the UI | **PARTIAL: UI safe by design, locked-with-visible-prompt NOT TESTED here** | Locked + prompt unavailable (no display): fails fast in 0.2 s with `InitError: Failed to create the collection: Prompt dismissed`. Locked + a visible prompt would block the *worker* until the user answers: `keyring`'s SecretService backend calls `collection.unlock()` without the `timeout` argument that SecretStorage 3.5 offers (read in the source). That block is on a worker thread so the UI does not freeze, provided the app shows "waiting for keychain" state. I did not lock the owner's keyring (would pop a GNOME prompt on their screen); how to test below |
| AppImage/.deb build can reach the Secret Service | **NOT TESTABLE until S4 (AppImage) exists** | see "Cannot be tested yet" |

### No-backend and degraded scenarios (`results/nobackend.txt`, `results/nobackend_probe.txt`)

| Scenario | Raw `keyring` result | `secret_probe.probe()` |
|---|---|---|
| Container-like: `env -i`-style, no DBUS, no XDG_RUNTIME_DIR | `NoKeyringError`, 0.13 s | `no_backend` |
| `DBUS_SESSION_BUS_ADDRESS` unset, `XDG_RUNTIME_DIR` set (no fallback to `/run/user/$UID/bus`) | `NoKeyringError`, 0.13 s | `no_backend` |
| Address points to a missing socket | `NoKeyringError`, 0.13 s | `no_backend` |
| Garbage address string | `NoKeyringError`, 0.14 s | `no_backend` |
| Socket file exists, nobody listening (stale) | `NoKeyringError`, 0.13 s | `no_backend` |
| Bus accepts connections but never speaks (wedged at connect) | `NoKeyringError`, 1.1 s (keyring's availability check gives up) | `no_backend` |
| Private session bus up, nothing provides `org.freedesktop.secrets` | `NoKeyringError`, 0.16 s | `no_backend` |
| `PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring` | `NoKeyringError`, 0.09 s | `no_backend` |
| `PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring` | **set/get/delete all "succeed"; `get` returns None** (silently discards) | `no_backend` (module not on the allow-list) |
| Private bus + fresh gnome-keyring, collection locked/uncreated, **no prompt UI** | `InitError: ... Prompt dismissed`, 0.2 s | `error` with detail |
| Private bus + gnome-keyring unlocked via `echo -n pw \| gnome-keyring-daemon --daemonize --unlock --components=secrets` (documented headless recipe) | full round trip OK, 0.2 to 0.8 s | `available` |
| Same unlocked daemon, then **SIGSTOP** (frozen service, the realistic hang) | **raw call hangs** (killed by `timeout 12`, exit 124; even `get_keyring()` can block, so nothing printed) | `unresponsive` after 5 s (daemon thread left behind) |

So: *absence* of a backend is cheap and clean; the only genuine hang is a service that exists but does not answer (frozen, or a prompt waiting). Both are covered by one rule: **run the probe/call in a worker with a timeout**.

## Design recommendation (feeds ADR-0004, NFR-SEC-001, NFR-SEC-002)

1. **Port**: `SecretStore` with `get/set/delete(profile_id, kind)` and a separate `probe()`; adapter = `keyring`. All calls in a worker (T1.2); never on the UI thread; `get_keyring()` also inside the worker.
2. **Pin allowed backends** (`secret_probe.ACCEPTED_BACKEND_MODULES`): SecretService (covers GNOME Keyring, KeePassXC, and KWallet 5.97+/6 via the Secret Service API, **verify** on a KDE machine), plus macOS/Windows modules later.
   Treat `fail` and **`null` (silently discards)** and any file/plaintext backend (`keyrings.alt`) as "no backend". Do not ship `keyrings.alt`. Set `PYTHON_KEYRING_BACKEND` or select the backend explicitly so a user config file cannot change this.
3. **Four statuses** from `probe()` (sketch in `secret_probe.py`): `available`, `no_backend`, `unresponsive` (timeout, default 5 s; covers locked-with-prompt and wedged), `error` (backend present but refused, e.g. prompt dismissed). Probe at first need (first time a profile with a password is saved or opened), not at startup; cache the status per session; re-probe on user request ("Try again").
4. **No-backend / error path (NFR-SEC-002)**: the app **never writes the secret anywhere**. When saving a password and the status is not `available`, show an explicit choice, default none selected:
   * "Ask each session (memory only)": profile saved *without* secret, a `password_policy = "prompt"` flag, prompt on connect, keep in memory for the session, zero it on close;
   * "Do not save": same flag, no session memory beyond the connect call.
   An **encrypted file** is a possible third option (user passphrase, KDF) but it is a new crypto surface for a solo developer and not required by NFR-SEC-002: recommend **not in the MVP**; revisit as ADR-0004 Release 2 item only if users ask (cost: key management, KDF choice, recovery; benefit: unattended use on headless boxes).
   Never retry silently, never fall back to plaintext, and never lose the profile because the secret failed to store.
5. **Unresponsive**: show "Waiting for the system keychain (unlock it if a prompt appeared)" with Cancel; on Cancel/timeout, offer the same two choices. Do not start a second probe while one is pending (a stuck daemon thread cannot be killed; keep one, flag the store as "stuck").
6. **Serialize** keyring access through one worker/lock (measured tails were not better serialized, but it avoids N D-Bus connections racing a locked-prompt flow and makes cancellation/status simple).
7. **Errors to handle**: `NoKeyringError`, `InitError`, `PasswordSetError`, `PasswordDeleteError` (deleting a missing entry), `KeyringLocked` (can be raised by some backends), generic `KeyringError`, and `jeepney` exceptions. Treat delete-missing as success.
8. **NFR-SEC-001 secret-scan test** is straightforward with this port: the profile JSON never contains secrets, and the scan test can use a fake `SecretStore` plus a real-backend integration test gated on `probe() == available`.

## How to test the locked keyring (not done here, owner-safe procedure)

Do it on a scratch session or when you can answer a prompt; it will open a GNOME unlock dialog on your screen.
1. `busctl --user call org.freedesktop.secrets /org/freedesktop/secrets org.freedesktop.Secret.Service Lock ao 1 /org/freedesktop/secrets/collection/login` (or Seahorse: right-click "Login" keyring, Lock).
2. `../.venv/bin/python s5_child.py --probe`: expect `unresponsive` after 5 s while the prompt waits (raw `s5_desktop.py` would block until you answer); then answer the prompt and rerun: `available`.
3. Cancel the prompt: expect status `error` ("Prompt dismissed") quickly.
Automated equivalent (with a prompter that has a display) needs Xvfb/Xephyr; Xvfb is not installed here, Xephyr would open a window on your desktop, so I did not.

## Cannot be tested until the AppImage exists (S4) or on other machines

* That the packaged binary (PyInstaller or similar) bundles `keyring.backends.SecretService`, `secretstorage`, `jeepney` and the `keyring.backends` entry points (backend discovery uses `importlib.metadata` entry points, a known packaging gotcha: **verify** with hidden imports) and that the AppImage can reach the session bus socket (`DBUS_SESSION_BUS_ADDRESS`, `/run/user/$UID/bus`).
* `.deb` vs AppImage vs sandboxed formats: Flatpak/Snap need the `org.freedesktop.portal.Secret` portal or a bus permission; not in the MVP plan, noted only.
* KWallet (no `kwalletd` installed here; `keyring.backends.kwallet` needs `dbus-python`, not installed), KeePassXC, other desktops, a real headless container image (I simulated the environment, not a container runtime), non-GNOME unlock flows (LUKS/PAM auto-unlock differences, autologin without keyring password, which produces a locked login keyring and a prompt at first use).
* macOS/Windows backends (out of MVP scope).

## Caveats

* Latency numbers were taken while the machine was loaded by another agent; medians are stable, tails are not. Re-measure on an idle machine before quoting.
* `with_NUL` round trip passed on GNOME Keyring; other Secret Service implementations (KWallet, KeePassXC) may differ: **verify** if NULs in secrets matter (they should not for Redis passwords; the profile editor can reject them).
* The `null` backend result depends on user/environment configuration being able to select it; pinning backends (rec. 2) removes the risk.
* `secret_probe.py` is a sketch, not production code.

## Recommendation summary

`keyring` (SecretService via SecretStorage/jeepney) is **fit for ADR-0004 on Ubuntu desktop**: correct, about 50 ms per operation, safe from a worker. No-backend is a clean `NoKeyringError`;
the only hang is a present-but-unresponsive/locked service, handled by a timed probe. Pin backends, never fall back, offer "ask each session" / "do not save" (NFR-SEC-002); defer an encrypted file.
Re-verify packaging and an end-to-end locked prompt once S4's AppImage exists.
