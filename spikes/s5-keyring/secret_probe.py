"""Design sketch for the app's secret-store port (feeds ADR-0004). THROWAWAY.

Contract: never touches the UI thread, never hangs the caller, never writes a secret anywhere except the
OS keychain, never falls back silently. The caller (a worker) gets one of four statuses and the UI decides.
"""
from __future__ import annotations

import enum
import threading
import uuid
from dataclasses import dataclass

SERVICE = "kelid-spike-s5"
# Only real OS-keychain backends are acceptable; 'fail' means none, 'null' silently discards (!),
# and file/plaintext backends (keyrings.alt) must never be pulled in by accident.
ACCEPTED_BACKEND_MODULES = (
    "keyring.backends.SecretService",   # GNOME Keyring, KWallet (>= 5.97 exposes the Secret Service API), KeePassXC
    "keyring.backends.kwallet",
    "keyring.backends.macOS",
    "keyring.backends.Windows",
)


class Status(enum.Enum):
    AVAILABLE = "available"                  # set/get/delete sentinel round trip worked
    NO_BACKEND = "no_backend"                # fail/null backend, or D-Bus/service absent -> offer NFR-SEC-002 choices
    UNRESPONSIVE_OR_LOCKED = "unresponsive"  # did not answer within the timeout (locked + prompt waiting, or wedged)
    ERROR = "error"                          # backend present but refused (e.g. prompt dismissed)


@dataclass
class ProbeResult:
    status: Status
    backend: str | None = None
    detail: str = ""


def probe(timeout: float = 5.0) -> ProbeResult:
    box: dict = {}

    def work():
        try:
            import keyring
            import keyring.errors
            kr = keyring.get_keyring()                     # may itself talk to D-Bus
            name = f"{type(kr).__module__}.{type(kr).__name__}"
            box["backend"] = name
            if not name.startswith(ACCEPTED_BACKEND_MODULES):
                box["res"] = ProbeResult(Status.NO_BACKEND, name, "not an OS keychain backend")
                return
            user = "probe-" + uuid.uuid4().hex[:12]
            try:
                keyring.set_password(SERVICE, user, "x")
                ok = keyring.get_password(SERVICE, user) == "x"
            finally:
                try:
                    keyring.delete_password(SERVICE, user)
                except Exception:
                    pass
            box["res"] = ProbeResult(Status.AVAILABLE if ok else Status.ERROR, name, "" if ok else "round trip mismatch")
        except Exception as e:  # noqa: BLE001  (NoKeyringError, InitError, PasswordSetError, jeepney errors...)
            import keyring.errors as ke
            st = Status.NO_BACKEND if isinstance(e, ke.NoKeyringError) else Status.ERROR
            box["res"] = ProbeResult(st, box.get("backend"), f"{type(e).__name__}: {str(e)[:120]}")

    th = threading.Thread(target=work, daemon=True, name="keyring-probe")  # daemon: a wedged call cannot block exit
    th.start()
    th.join(timeout)
    if th.is_alive():
        return ProbeResult(Status.UNRESPONSIVE_OR_LOCKED, box.get("backend"), f"no answer within {timeout}s; thread left behind (daemon)")
    return box["res"]
