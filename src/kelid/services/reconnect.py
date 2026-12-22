"""Reconnect policy and the connection state vocabulary (T2.1, FR-CONN-014). Pure and Qt-free."""
from __future__ import annotations

import random
import socket
import ssl
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Protocol

from kelid.services.ssh_errors import SshError


class Scheduler(Protocol):
    def post_delayed(self, ms: int, fn: Callable[[], None]) -> None: ...   # may be called from any thread


class ConnState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    STOPPED = "stopped"           # the user stopped the retries
    FAILED = "failed"             # first connect failed, or the retries were exhausted / fatal


@dataclass(frozen=True)
class ConnStatus:
    state: ConnState
    attempt: int = 0
    retry_in: float | None = None   # seconds until the next attempt (RECONNECTING)
    error: str = ""
    epoch: int = 0                  # increments on every successful connect
    max_attempts: int = 0


@dataclass(frozen=True)
class BackoffPolicy:
    base_s: float = 1.0
    factor: float = 2.0
    cap_s: float = 30.0
    jitter: float = 0.25
    max_attempts: int = 10            # 0 = unlimited
    heartbeat_s: float = 15.0         # idle PING so a dead socket is noticed without a user action (0 = off)

    def delay(self, attempt: int, rnd: Callable[[], float] = random.random) -> float:
        """Seconds to wait before attempt number `attempt` (1-based; attempt 1 is a short pause)."""
        d = min(self.cap_s, self.base_s * self.factor ** max(attempt - 1, 0))
        return max(0.0, d * (1 + self.jitter * (2 * rnd() - 1)))


class ConnectionLost(ConnectionError):
    """Raised to callers while the connection is down (or when it just dropped)."""

    def __init__(self, message: str = "Connection lost", epoch: int = 0):
        super().__init__(message)
        self.epoch = epoch


def is_connection_loss(exc: BaseException) -> bool:
    """True for a dead socket or a server that is not ready (worth reconnecting); False for server errors."""
    if isinstance(exc, ConnectionLost):
        return True
    if isinstance(exc, SshError):
        return not exc.fatal           # an unreachable SSH host or a dropped tunnel is worth retrying; a refused login is not
    import redis
    name = type(exc).__name__
    text = str(exc).upper()
    if isinstance(exc, redis.exceptions.ResponseError):
        return text.startswith(("LOADING", "MASTERDOWN", "TRYAGAIN", "CLUSTERDOWN")) or name == "BusyLoadingError"
    return isinstance(exc, (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError,
                            ConnectionError, TimeoutError, socket.timeout, OSError, EOFError))


def is_fatal(exc: BaseException) -> bool:
    """Retrying cannot help (and a bad password retried can lock the account): auth, TLS trust, unknown host."""
    if isinstance(exc, SshError):
        return exc.fatal
    import redis
    if isinstance(exc, (redis.exceptions.AuthenticationError, redis.exceptions.AuthenticationWrongNumberOfArgsError)):
        return True
    if isinstance(exc, ssl.SSLCertVerificationError):
        return True
    t = str(exc).upper()
    if isinstance(exc, redis.exceptions.ResponseError) and t.startswith(("WRONGPASS", "NOAUTH", "NOPERM", "ERR INVALID PASSWORD")):
        return True
    return "invalid username-password" in str(exc).lower() or "authentication" in str(exc).lower() and "required" in str(exc).lower()
