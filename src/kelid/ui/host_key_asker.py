"""Ask the user about an unknown SSH host key from a worker thread (ADR-0028 point 6). Qt-free: the dialog and the hop to the
UI thread are injected. The worker blocks here (up to the timeout); the dialog runs on the UI thread. Cancel, Esc, a closed
window and the timeout all mean "do not trust"."""
from __future__ import annotations

from concurrent.futures import Future, TimeoutError as FutureTimeout
from typing import Callable

from kelid.services.ssh_tunnel import HostKeyInfo
from kelid.ui.confirm_dialog_presenter import ConfirmHost, ConfirmSpec

TIMEOUT_S = 120.0


def host_key_spec(info: HostKeyInfo, server_name: str, env: str) -> ConfirmSpec:
    kind = info.key_type.removeprefix("ssh-").upper() if info.key_type.startswith("ssh-") else info.key_type
    which = f" (jump server {info.hop + 1} in the chain)" if info.hop > 0 else ""
    body = (f"Kelid has not seen the SSH server {info.host}:{info.port}{which} before, for the server \"{server_name}\" ({env}).\n\n"
            f"{kind} key fingerprint:\n{info.fingerprint}\n\n"
            "Check it against the fingerprint your administrator gave you (ssh-keygen -lf on the server). "
            "Only trust it if it matches. Nothing, not even your password, has been sent yet.")
    return ConfirmSpec("Unknown SSH host", body, ok_label="Trust and connect", decision=True)


class HostKeyAsker:
    def __init__(self, post_ui: Callable[[Callable[[], None]], None], ask_confirm: ConfirmHost, server_name: str, env: str,
                 timeout: float = TIMEOUT_S):
        self._post_ui, self._ask, self._name, self._env, self._timeout = post_ui, ask_confirm, server_name, env, timeout
        self._pending: set[Future] = set()

    def __call__(self, info: HostKeyInfo) -> bool:
        answer: Future = Future()
        self._pending.add(answer)

        def show() -> None:
            if answer.done():
                return
            accepted: list[bool] = []
            try:
                self._ask(host_key_spec(info, self._name, self._env), lambda: accepted.append(True))   # blocks until the dialog closes
            finally:
                if not answer.done():
                    answer.set_result(bool(accepted))

        self._post_ui(show)
        try:
            return bool(answer.result(timeout=self._timeout))
        except FutureTimeout:
            answer.cancel()
            if not answer.done():
                answer.set_result(False)
            return False
        finally:
            self._pending.discard(answer)

    def cancel_all(self) -> None:
        """The session was closed while a prompt was waiting: answer "no" so the worker is released."""
        for f in list(self._pending):
            if not f.done():
                f.set_result(False)
