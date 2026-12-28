"""Decide whether to trust an SSH host key (FR-CONN-011, ADR-0028). Qt-free.

- A key already stored for the host: trusted.
- No key stored: ask the user (the prompter may block; it runs on the tunnel's thread), and remember the key only if they accept.
- A key stored but a different one offered (or another key type): never asked, never accepted. SshHostKeyChanged.
"""
from __future__ import annotations

from typing import Callable

from kelid.services.known_hosts import KnownHosts
from kelid.services.ssh_errors import SshHostKeyChanged
from kelid.services.ssh_tunnel import HostKeyInfo

# a stored key type -> the signature algorithms a server may use to prove it (an RSA key signs with SHA-2 only)
_ALGS = {"ssh-rsa": ["rsa-sha2-512", "rsa-sha2-256"]}

Prompter = Callable[[HostKeyInfo], bool]


class HostKeyPolicy:
    def __init__(self, known: KnownHosts, prompter: Prompter | None):
        self._known, self._prompter = known, prompter

    def algorithms(self, host: str, port: int) -> list[str] | None:
        """Host-key algorithms to offer: only those of the keys already stored, so a downgrade cannot start a new first use."""
        stored = self._known.for_host(host, port)
        if not stored:
            return None
        out: list[str] = []
        for k in stored:
            for a in _ALGS.get(k.key_type, [k.key_type]):
                if a not in out:
                    out.append(a)
        return out

    def cancel_pending(self) -> None:
        """The session closed while a prompt was open: release the waiting thread (answer: do not trust)."""
        cancel = getattr(self._prompter, "cancel_all", None)
        if callable(cancel):
            cancel()

    def __call__(self, info: HostKeyInfo) -> bool:
        stored = self._known.for_host(info.host, info.port)
        if any(k.key_type == info.key_type and k.fingerprint == info.fingerprint for k in stored):
            return True
        if stored:
            old = stored[0]
            raise SshHostKeyChanged(
                f"The SSH host key of {info.host}:{info.port} has changed. Stored: {old.key_type} {old.fingerprint} "
                f"(trusted on {old.added}). Offered now: {info.key_type} {info.fingerprint}. Someone may be intercepting "
                f"the connection. If the server was reinstalled on purpose, use Forget host key in the server's settings "
                f"(it is kept in {self._known.path}) and connect again.")
        if self._prompter is None or not self._prompter(info):
            return False
        self._known.add(info.host, info.port, info.key_type, info.fingerprint)
        return True
