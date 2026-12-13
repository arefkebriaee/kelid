"""Connection classes that report every command to a CommandObserver at the transport.

Hooking here (and not in Session._exec) covers redis-py's own handshake (HELLO / AUTH / SELECT),
pipelines and the PING / INFO that open_client sends, so the log shows what the server really gets.
"""
from __future__ import annotations

from collections import deque


def observe(base, observer):
    class ObservedConnection(base):
        def _kq(self) -> deque:
            q = self.__dict__.get("_kelid_tokens")
            if q is None:
                q = self.__dict__["_kelid_tokens"] = deque()
            return q

        def send_command(self, *args, **kwargs):
            token = observer.begin(args)
            self._kq().append(token)
            try:
                return super().send_command(*args, **kwargs)
            except BaseException as exc:
                self._finish(False, f"{type(exc).__name__}: {exc}")
                raise

        def pack_commands(self, commands):
            commands = list(commands)
            for cmd in commands:
                self._kq().append(observer.begin(tuple(cmd)))
            return super().pack_commands(commands)

        def read_response(self, *args, **kwargs):
            try:
                resp = super().read_response(*args, **kwargs)
            except BaseException as exc:
                self._finish(False, f"{type(exc).__name__}: {exc}")
                raise
            self._finish(True, "")
            return resp

        def _finish(self, ok: bool, error: str) -> None:
            q = self._kq()
            if q:
                observer.end(q.popleft(), ok, error)

        def disconnect(self, *args, **kwargs):
            q = self._kq()
            while q:
                observer.end(q.popleft(), False, "disconnected")
            return super().disconnect(*args, **kwargs)

    ObservedConnection.__name__ = f"Observed{base.__name__}"
    return ObservedConnection
