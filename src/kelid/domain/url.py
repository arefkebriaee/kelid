"""Parse redis:// and rediss:// URLs into form values (FR-CONN-015)."""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import unquote, urlsplit


class UrlError(ValueError):
    pass


@dataclass
class ParsedUrl:
    host: str
    port: int
    db: int
    username: str
    password: str
    tls: bool


def parse_redis_url(text: str) -> ParsedUrl:
    text = text.strip().strip("\"'`<>").strip()
    if text[:5].lower() == "jdbc:":  # JDBC-style URLs: jdbc:redis://host:6379/0
        text = text[5:]
    try:
        parts = urlsplit(text)
        scheme = parts.scheme.lower()
        if scheme not in ("redis", "rediss"):
            raise UrlError("URL must start with redis://, rediss:// or jdbc:redis://")
        host = parts.hostname or ""
        if not host:
            raise UrlError("URL has no host")
        port = parts.port or 6379
        path = parts.path.strip("/")
        db = 0
        if path:
            if not path.isdigit():
                raise UrlError("Database in the URL must be a number")
            db = int(path)
        user = unquote(parts.username or "")
        pwd = unquote(parts.password or "")
    except ValueError as exc:  # bad port etc.
        if isinstance(exc, UrlError):
            raise
        raise UrlError(f"Invalid URL: {exc}") from exc
    return ParsedUrl(host, port, db, user, pwd, scheme == "rediss")
