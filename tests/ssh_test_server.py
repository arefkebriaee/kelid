"""An in-process SSH server for tests (no real sshd, no Docker). It listens on 127.0.0.1, accepts one user with a password,
and lets clients open direct-tcpip channels to any local port, which is what a tunnel needs. Also an echo TCP server as the
"Redis" behind it.
"""
from __future__ import annotations

import asyncio
import socket
import socketserver
import threading

import asyncssh


class _Server(asyncssh.SSHServer):
    def __init__(self, owner: "SshTestServer"):
        self._owner = owner

    def connection_made(self, conn) -> None:
        self._owner.conns.append(conn)

    def begin_auth(self, username: str) -> bool:
        return True

    def password_auth_supported(self) -> bool:
        return self._owner.allow_password

    def public_key_auth_supported(self) -> bool:
        return bool(self._owner.authorized_keys)

    def validate_public_key(self, username: str, key) -> bool:
        self._owner.key_attempts.append(username)
        return username == self._owner.user and any(key == k for k in self._owner.authorized_keys)

    def validate_password(self, username: str, password: str) -> bool:
        self._owner.login_attempts.append((username, password))
        return username == self._owner.user and password == self._owner.password

    def connection_requested(self, dest_host: str, dest_port: int, orig_host: str, orig_port: int):
        self._owner.forward_requests.append((dest_host, dest_port))
        if self._owner.refuse_forwarding:
            return False
        return True        # asyncssh then connects to dest_host:dest_port itself


class SshTestServer:
    def __init__(self, user: str = "deploy", password: str = "correct horse", port: int = 0):
        self.user, self.password = user, password
        self.login_attempts: list[tuple[str, str]] = []
        self.forward_requests: list[tuple[str, int]] = []
        self.refuse_forwarding = False
        self.allow_password = True
        self.authorized_keys: list = []          # public keys (asyncssh SSHKey) allowed to log in
        self.key_attempts: list[str] = []
        self.conns: list = []
        self.host_key = asyncssh.generate_private_key("ssh-ed25519")
        self._want_port = port
        self.port = 0
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._acceptor = None

    @property
    def fingerprint(self) -> str:
        return self.host_key.get_fingerprint("sha256")

    def start(self) -> "SshTestServer":
        self._thread.start()

        async def go():
            return await asyncssh.listen("127.0.0.1", self._want_port, server_factory=lambda: _Server(self),
                                         server_host_keys=[self.host_key])
        self._acceptor = asyncio.run_coroutine_threadsafe(go(), self._loop).result(10)
        self.port = self._acceptor.get_port()
        return self

    def stop(self) -> None:
        async def go():
            self._acceptor.close()
            await self._acceptor.wait_closed()
        try:
            asyncio.run_coroutine_threadsafe(go(), self._loop).result(10)
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(10)
            self._loop.close()

    def drop_connections(self, close_listener: bool = True) -> None:
        """Simulate the SSH server dying: abort every open connection (and, by default, stop accepting new ones)."""
        async def go():
            if close_listener:
                self._acceptor.close()
            for conn in list(self.conns):
                conn.abort()
        asyncio.run_coroutine_threadsafe(go(), self._loop).result(10)


class EchoServer:
    """A TCP server that sends back what it receives: the stand-in for Redis."""

    def __init__(self) -> None:
        class Handler(socketserver.BaseRequestHandler):
            def handle(self_inner):
                while True:
                    data = self_inner.request.recv(4096)
                    if not data:
                        return
                    self_inner.request.sendall(data)

        class Srv(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._srv = Srv(("127.0.0.1", 0), Handler)
        self.port = self._srv.server_address[1]
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()
        self._thread.join(5)


def echo_roundtrip(port: int, payload: bytes = b"PING\r\n") -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(payload)
        return s.recv(4096)
