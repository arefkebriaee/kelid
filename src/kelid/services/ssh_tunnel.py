"""SSH tunnel (ADR-0028, ADR-0029). Qt-free.

open_tunnel() connects through the hop, checks the host key BEFORE any credential is sent, and opens a listener on
127.0.0.1 (random port) that forwards to the target Redis host as seen from the hop. One private event-loop thread
per tunnel; close() stops the listener, the SSH connection and the thread and is safe to call again.

Slice 6 scope: one hop; password, private key (with passphrase) or SSH agent authentication. The jump chain comes later.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
from dataclasses import dataclass
from typing import Callable, Sequence

import asyncssh

from kelid.domain.ssh import SshHop
from kelid.services.ssh_errors import (SshAgentUnavailable, SshAuthFailed, SshError, SshPassphraseWrong, SshForwardRefused, SshHostKeyChanged, SshHostKeyRejected,  # noqa: F401  (re-exported)
                                       SshTunnelDropped, SshUnreachable)

logging.getLogger("asyncssh").setLevel(logging.WARNING)      # library debug text could carry secrets: never forwarded

LOOPBACK = "127.0.0.1"
HOST_KEY_ALGS = ("ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
                 "rsa-sha2-512", "rsa-sha2-256")      # no ssh-rsa (SHA-1) and no DSA
KEEPALIVE_SECONDS = 20
KEEPALIVE_MISSES = 3


@dataclass(frozen=True)
class HostKeyInfo:
    hop: int            # index in the chain
    host: str
    port: int
    key_type: str       # for example "ssh-ed25519"
    fingerprint: str    # "SHA256:..." as ssh-keygen -lf prints it


# Return True to trust this key now. Called on the tunnel's loop thread before any credential is sent; it may block
# (the GUI waits for the user there). No verifier = every host key is refused.
HostKeyVerifier = Callable[[HostKeyInfo], bool]
# hop index -> the hop's saved secret: the password for password auth, the key passphrase for key auth
PasswordProvider = Callable[[int], "str | None"]


class _Client(asyncssh.SSHClient):
    def __init__(self, tunnel_state: "_State", hop_index: int, verifier: HostKeyVerifier | None):
        self._state, self._hop, self._verifier = tunnel_state, hop_index, verifier

    def validate_host_public_key(self, host: str, addr: str, port: int, key) -> bool:
        if self._verifier is None:
            return False
        info = HostKeyInfo(self._hop, host, port, key.algorithm.decode() if isinstance(key.algorithm, bytes) else str(key.algorithm),
                           key.get_fingerprint("sha256"))
        try:
            return bool(self._verifier(info))
        except SshError as exc:
            self._state.verifier_error = exc
            return False

    def connection_lost(self, exc: Exception | None) -> None:
        self._state.lost(exc)


class _State:
    """Shared between the loop thread and the caller: what happened to the connection."""

    def __init__(self) -> None:
        self.closing = False
        self.dead = False
        self.verifier_error: SshError | None = None      # raised by the verifier (for example "host key changed")
        self.callbacks: list[Callable[[], None]] = []
        self.lock = threading.Lock()

    def lost(self, _exc: Exception | None) -> None:
        with self.lock:
            if self.dead:
                return
            self.dead = True
            callbacks = [] if self.closing else list(self.callbacks)
        for cb in callbacks:
            try:
                cb()
            except Exception:
                pass


class SshTunnel:
    host = LOOPBACK

    def __init__(self, loop: asyncio.AbstractEventLoop, thread: threading.Thread, conn, listener, state: _State, agent=None):
        self._loop, self._thread, self._conn, self._listener, self._state = loop, thread, conn, listener, state
        self._agent = agent             # the ssh-agent connection that signs for agent auth, closed with the tunnel
        self.port: int = listener.get_port()
        self._closed = False
        self._close_lock = threading.Lock()

    @property
    def alive(self) -> bool:
        return not self._closed and not self._state.dead

    def on_closed(self, callback: Callable[[], None]) -> None:
        """Call back (on the tunnel's thread) if the connection is lost. Not called after close()."""
        with self._state.lock:
            if self._state.dead and not self._state.closing:
                run_now = True
            else:
                run_now = False
                self._state.callbacks.append(callback)
        if run_now:
            callback()

    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        self._state.closing = True
        try:
            asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop).result(timeout=10)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=10)
        if not self._thread.is_alive():
            self._loop.close()          # releases the loop's own file descriptors

    async def _shutdown(self) -> None:
        # stop accepting, then close the SSH connection (that ends every forwarded channel and its local socket);
        # only then wait for the listener: asyncio's wait_closed() waits for open local sockets (Python 3.12)
        self._listener.close()
        self._conn.close()
        try:
            await asyncio.wait_for(self._conn.wait_closed(), 3)
        except Exception:
            self._conn.abort()
        try:
            await asyncio.wait_for(self._listener.wait_closed(), 3)
        except Exception:
            pass
        _close_agent(self._agent)


def _classify(exc: BaseException, hop: SshHop) -> SshError:
    where = f"{hop.host}:{hop.port}"
    if isinstance(exc, SshError):
        return exc
    if isinstance(exc, asyncssh.HostKeyNotVerifiable):
        return SshHostKeyRejected(f"The host key of {where} was not trusted.")
    if isinstance(exc, asyncssh.PermissionDenied):
        what = "user or password" if hop.auth == "password" else "user or key"
        return SshAuthFailed(f"The SSH server {where} refused the login (wrong {what}).")
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return SshUnreachable(f"Timed out connecting to the SSH server {where}.")
    if isinstance(exc, (OSError, asyncssh.DisconnectError, asyncssh.ConnectionLost)):
        # the text of an OSError holds host and reason only (no credentials); other library text is not repeated
        detail = f": {exc}" if isinstance(exc, OSError) else ""
        return SshUnreachable(f"Could not reach the SSH server {where}{detail}")
    return SshError(f"SSH connection to {where} failed ({type(exc).__name__}).")


def _algorithms(verifier, hop: SshHop) -> list[str]:
    """The verifier may pin the algorithms of a host it already knows; otherwise the safe default list."""
    pinned = getattr(verifier, "algorithms", None)
    algs = pinned(hop.host, hop.port) if callable(pinned) else None
    allowed = [a for a in (algs or HOST_KEY_ALGS) if a in HOST_KEY_ALGS]
    return allowed or list(HOST_KEY_ALGS)


def _close_agent(agent) -> None:
    if agent is not None:
        try:
            agent.close()
        except Exception:
            pass


async def _auth_options(hop: SshHop, secret: str | None) -> tuple[dict, object]:
    """Authentication arguments for asyncssh and the agent connection to close later (or None). No ~/.ssh scan, ever."""
    where = f"{hop.host}:{hop.port}"
    if hop.auth == "password":
        if not secret:
            raise SshAuthFailed(f"No password is saved for the SSH server {where}.")
        return dict(password=secret, preferred_auth="password", public_key_auth=False, password_auth=True,
                    client_keys=None), None
    common = dict(preferred_auth="publickey", public_key_auth=True, password_auth=False)
    if hop.auth == "key":
        if not hop.key_path.strip():
            raise SshAuthFailed(f"No private key file is set for the SSH server {where}.")
        path = os.path.expanduser(hop.key_path.strip())
        try:
            key = await asyncio.get_running_loop().run_in_executor(None, lambda: asyncssh.read_private_key(path, secret or None))
        except OSError as exc:
            raise SshAuthFailed(f"The SSH key file could not be read ({exc.strerror or 'error'}): {path}") from None
        except (asyncssh.KeyImportError, asyncssh.KeyEncryptionError) as exc:
            if any(w in str(exc).lower() for w in ("passphrase", "decrypt")):
                raise SshPassphraseWrong("The SSH key needs its passphrase, and the one given (or saved) is wrong or missing.") from None
            raise SshAuthFailed(f"The file is not a usable SSH private key: {path}") from None
        return dict(client_keys=[key], **common), None
    if hop.auth == "agent":
        sock = os.environ.get("SSH_AUTH_SOCK", "").strip()
        if not sock:
            raise SshAgentUnavailable("No SSH agent was found (SSH_AUTH_SOCK is not set). Start one and add a key with ssh-add.")
        try:
            agent = await asyncssh.connect_agent(sock)
        except (OSError, asyncssh.Error):
            raise SshAgentUnavailable("The SSH agent could not be reached. Check that it is running (SSH_AUTH_SOCK).") from None
        try:
            keys = await agent.get_keys()
        except BaseException:
            _close_agent(agent)
            raise SshAgentUnavailable("The SSH agent did not answer.") from None
        if not keys:
            _close_agent(agent)
            raise SshAuthFailed("The SSH agent holds no keys. Add one with ssh-add.")
        return dict(client_keys=list(keys), **common), agent
    raise ValueError(f"unknown SSH auth method: {hop.auth!r}")


async def _connect(hops: Sequence[SshHop], password_for: PasswordProvider | None, verifier: HostKeyVerifier | None,
                   state: _State, connect_timeout: float):
    """Returns (connection, agent connection or None)."""
    hop = hops[0]
    algs = _algorithms(verifier, hop)
    pinned = algs != list(HOST_KEY_ALGS)
    auth, agent = await _auth_options(hop, password_for(0) if password_for else None)
    try:
        conn = await asyncio.wait_for(asyncssh.connect(
            hop.host, hop.port, username=hop.user or None,
            client_factory=lambda: _Client(state, 0, verifier),
            known_hosts=(),                      # nothing is pre-trusted: every key goes through the verifier
            server_host_key_algs=algs, kbdint_auth=False,
            agent_path=None, agent_forwarding=False, config=None,        # no agent forwarding, no ssh_config
            keepalive_interval=KEEPALIVE_SECONDS, keepalive_count_max=KEEPALIVE_MISSES,
            login_timeout=connect_timeout, **auth), timeout=connect_timeout + 5)
        return conn, agent
    except BaseException as exc:
        _close_agent(agent)
        if state.verifier_error is not None:
            raise state.verifier_error from None
        if pinned and isinstance(exc, asyncssh.KeyExchangeFailed):
            # we only offered the key type already trusted for this host and the server would not use it
            raise SshHostKeyChanged(f"The SSH server {hop.host}:{hop.port} no longer offers the host key type Kelid trusts "
                                    "for it. If its key was replaced on purpose, remove its line from Kelid's known_hosts "
                                    "file and connect again.") from None
        raise _classify(exc, hop) from None


def open_tunnel(hops: Sequence[SshHop], target_host: str, target_port: int, *, password_for: PasswordProvider | None = None,
                verifier: HostKeyVerifier | None = None, connect_timeout: float = 10.0) -> SshTunnel:
    """Open the tunnel and return once 127.0.0.1:<port> forwards to target_host:target_port. Raises SshError."""
    if len(hops) != 1:
        raise ValueError("this version supports exactly one SSH hop")
    if hops[0].auth not in ("password", "key", "agent"):
        raise ValueError(f"unknown SSH auth method: {hops[0].auth!r}")
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, name="kelid-ssh-tunnel", daemon=True)
    thread.start()
    state = _State()

    async def start():
        conn, agent = await _connect(hops, password_for, verifier, state, connect_timeout)
        try:
            listener = await conn.forward_local_port(LOOPBACK, 0, target_host, target_port)
        except BaseException:
            conn.close()
            _close_agent(agent)
            raise
        return conn, listener, agent

    try:
        conn, listener, agent = asyncio.run_coroutine_threadsafe(start(), loop).result()
    except BaseException as exc:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=10)
        if not thread.is_alive():
            loop.close()
        if isinstance(exc, SshError):
            raise
        raise _classify(exc, hops[0]) from None
    return SshTunnel(loop, thread, conn, listener, state, agent)
