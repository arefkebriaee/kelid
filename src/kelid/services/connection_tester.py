"""Test a connection without saving (FR-CONN-017) and classify failures (FR-CONN-016).

Read-only: sends PING and INFO server only.
"""
from __future__ import annotations

import socket
import ssl
from dataclasses import dataclass

from kelid.domain.profile import ConnectionProfile
from kelid.services.ssh_errors import SshError


@dataclass
class TestResult:
    __test__ = False
    ok: bool
    summary: str
    detail: str = ""  # server's original error text, verbatim


def classify_error(exc: BaseException) -> tuple[str, str]:
    """Return (class label, actionable message)."""
    chain: list[BaseException] = []
    cur: BaseException | None = exc
    while cur is not None and cur not in chain:
        chain.append(cur)
        cur = cur.__cause__ or cur.__context__
    for e in chain:      # an SSH failure is named as such first: its text must not be mistaken for a Redis or socket error
        if isinstance(e, SshError):
            return e.label, str(e)
    text = " ".join(str(e) for e in chain).lower()
    kinds = tuple(type(e).__name__ for e in chain)

    if any(isinstance(e, socket.gaierror) for e in chain) or "name or service not known" in text \
            or "nodename nor servname" in text or "temporary failure in name resolution" in text:
        return "DNS failure", "The host name could not be resolved. Check the host."
    if any(isinstance(e, ssl.SSLCertVerificationError) for e in chain) or "certificate verify failed" in text:
        if "expired" in text:
            return "certificate expired", "The server certificate has expired."
        if "hostname" in text or "ip address mismatch" in text:
            return "certificate hostname mismatch", "The certificate does not match the host. Set a server name (SNI) override."
        return "certificate untrusted", "The server certificate is not trusted. Add a CA file."
    if any(isinstance(e, ssl.SSLError) for e in chain) or "ssl" in text and "handshake" in text:
        return "TLS handshake failed", "The TLS handshake failed. Check the TLS settings and client certificate."
    if "wrongpass" in text or "invalid username-password" in text or "authentication" in text \
            or "noauth" in text or "auth <password> called without" in text:
        return "authentication failed", "Authentication failed. Check the username and password."
    if "noperm" in text:
        return "NOPERM", "The user is not allowed to run a required command."
    if "db index is out of range" in text or "invalid db index" in text:
        return "wrong DB index", "The database index is not available on this server."
    if "loading" in text:
        return "LOADING", "The server is still loading its dataset. Try again shortly."
    if "masterdown" in text:
        return "MASTERDOWN", "The replica cannot reach its master."
    if isinstance(exc, (TimeoutError, socket.timeout)) or any("timeout" in k.lower() for k in kinds) \
            or "timed out" in text:
        return "timeout", "The server did not answer in time. Check the host, port and firewall."
    if any(isinstance(e, ConnectionRefusedError) for e in chain) or "connection refused" in text \
            or "error 111" in text:
        return "connection refused", "Nothing is listening on that host and port."
    return "error", "Could not connect."


def test_connection(p: ConnectionProfile, password: str | None, observer=None, *, tunnel_opener=None,
                    ssh_password_provider=None, host_key_verifier=None) -> TestResult:
    """Open the SSH tunnel first when the profile has one, then Redis through it. Everything is closed afterwards."""
    from kelid.services.client_factory import open_client

    tunnel = None
    try:
        endpoint = None
        if p.ssh:
            opener = tunnel_opener
            if opener is None:
                from kelid.services.ssh_tunnel import open_tunnel as opener
            tunnel = opener(p.ssh, p.host, p.port, password_for=ssh_password_provider, verifier=host_key_verifier,
                            connect_timeout=p.connect_timeout)
            endpoint = (tunnel.host, tunnel.port)
        client, proto, product, version = (open_client(p, password, observer, endpoint=endpoint) if endpoint
                                           else open_client(p, password, observer))
    except Exception as exc:
        if tunnel is not None:
            tunnel.close()
        label, message = classify_error(exc)
        return TestResult(False, f"{label[:1].upper()}{label[1:]}: {message}", str(exc))
    try:
        client.close()
    except Exception:
        pass
    if tunnel is not None:
        tunnel.close()
    via = " through the SSH tunnel" if tunnel is not None else ""
    return TestResult(True, f"Connected{via}: {product} {version} (RESP{proto}) in DB {p.db}")
