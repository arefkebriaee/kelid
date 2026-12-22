"""Build redis-py clients from a profile (shared by Test connection and Session)."""
from __future__ import annotations

from kelid.domain.profile import ConnectionProfile


def _sni_connection(server_name: str):
    """SSLConnection that verifies/sends SNI for server_name while connecting to the real host (FR-CONN-007)."""
    import redis

    class SniConnection(redis.SSLConnection):
        def _wrap_socket_with_ssl(self, sock):
            real = self.host
            self.host = server_name
            try:
                return super()._wrap_socket_with_ssl(sock)
            finally:
                self.host = real

    return SniConnection


def kw_pool(kw: dict) -> dict:
    """Redis(**kw) arguments -> ConnectionPool arguments (ssl flag is implied by the class)."""
    out = {k: v for k, v in kw.items() if k != "ssl"}
    return out


def make_client(p: ConnectionProfile, password: str | None, protocol: int | None, observer=None,
                endpoint: tuple[str, int] | None = None):
    import redis

    from kelid.services.observed_connection import observe

    # through an SSH tunnel we connect to the tunnel's local port, but TLS must still be checked against the real host name
    host, port = endpoint or (p.host, p.port)
    tls_name = p.tls_server_name or (p.host if endpoint else "")
    kw: dict = dict(
        host=host, port=port, db=p.db,
        username=p.username or None, password=password or None,
        socket_connect_timeout=p.connect_timeout, socket_timeout=p.command_timeout, socket_keepalive=True,
        # no hidden retries: failures surface at once with their classified message
        retry=redis.retry.Retry(redis.backoff.NoBackoff(), 0),
        driver_info=None,      # no CLIENT SETINFO: the handshake sends only HELLO / AUTH / SELECT
    )
    if protocol is not None:
        kw["protocol"] = protocol
    if p.tls:
        kw["ssl"] = True
        kw["ssl_cert_reqs"] = "none" if p.tls_skip_verify else "required"
        if p.tls_skip_verify:
            kw["ssl_check_hostname"] = False
        if p.tls_ca_file:
            kw["ssl_ca_certs"] = p.tls_ca_file
        if p.tls_cert_file:
            kw["ssl_certfile"] = p.tls_cert_file
        if p.tls_key_file:
            kw["ssl_keyfile"] = p.tls_key_file
    base = (_sni_connection(tls_name) if p.tls and tls_name
            else redis.SSLConnection if p.tls else redis.Connection)
    if observer is not None or (p.tls and tls_name):
        if observer is not None:
            base = observe(base, observer, getattr(observer, "guard", None))
        return redis.Redis(connection_pool=redis.ConnectionPool(connection_class=base, **kw_pool(kw)))
    return redis.Redis(**kw)


def open_client(p: ConnectionProfile, password: str | None, observer=None, endpoint: tuple[str, int] | None = None):
    """Connect, negotiate RESP (auto: 3 then 2) and read the server identity. Read-only: PING + INFO server.

    Returns (client, protocol, product, version). Raises the underlying exception on failure.
    """
    import redis

    order = {"auto": [3, 2], "2": [2], "3": [3]}[p.resp]
    last: BaseException | None = None
    for proto in order:
        client = None
        try:
            client = make_client(p, password, proto, observer, endpoint)
            client.ping()
            info = client.info("server")
            if "valkey_version" in info:
                product, version = "Valkey", info["valkey_version"]
            else:
                product, version = "Redis", info.get("redis_version", "?")
            return client, proto, product, version
        except redis.exceptions.ResponseError as exc:
            last = exc
            _close(client)
            if p.resp == "auto" and proto == 3 and "unknown command" in str(exc).lower():
                continue
            break
        except Exception as exc:
            last = exc
            _close(client)
            break
    assert last is not None
    raise last


def _close(client) -> None:
    if client is not None:
        try:
            client.close()
        except Exception:
            pass
