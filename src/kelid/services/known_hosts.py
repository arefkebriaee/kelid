"""Kelid's own record of trusted SSH host keys (ADR-0028 points 3 to 5). Never touches ~/.ssh/known_hosts.

One line per trusted key: "<host>:<port> <key type> <SHA256:fingerprint> <date first trusted>". Plain host names, so the
user can read and edit the file. Mode 0600. A host can hold several key types (an RSA and an Ed25519 key of one server).
"""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path


def default_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "kelid" / "known_hosts"


@dataclass(frozen=True)
class KnownKey:
    host: str
    port: int
    key_type: str
    fingerprint: str
    added: str          # ISO date

    def line(self) -> str:
        return f"{self.host}:{self.port} {self.key_type} {self.fingerprint} {self.added}"


def _parse(line: str) -> KnownKey | None:
    parts = line.split()
    if len(parts) != 4 or line.lstrip().startswith("#"):
        return None
    hostport, key_type, fp, added = parts
    host, _, port = hostport.rpartition(":")
    if not host or not port.isdigit() or not fp.startswith("SHA256:"):
        return None
    return KnownKey(host.strip("[]"), int(port), key_type, fp, added)


class KnownHosts:
    def __init__(self, path: Path | None = None):
        self.path = path or default_path()

    def all(self) -> list[KnownKey]:
        if not self.path.exists():
            return []
        return [k for k in (_parse(l) for l in self.path.read_text(encoding="utf-8").splitlines()) if k]

    def for_host(self, host: str, port: int) -> list[KnownKey]:
        h = host.lower()
        return [k for k in self.all() if k.host.lower() == h and k.port == port]

    def add(self, host: str, port: int, key_type: str, fingerprint: str) -> KnownKey:
        key = KnownKey(host, port, key_type, fingerprint, date.today().isoformat())
        if any(k.key_type == key_type and k.fingerprint == fingerprint for k in self.for_host(host, port)):
            return key
        self._write([*self.all(), key])
        return key

    def forget(self, host: str, port: int) -> int:
        """Remove every stored key of a host. Returns how many were removed."""
        keep = [k for k in self.all() if not (k.host.lower() == host.lower() and k.port == port)]
        removed = len(self.all()) - len(keep)
        if removed:
            self._write(keep)
        return removed

    def _write(self, keys: list[KnownKey]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("# Kelid trusted SSH host keys. Remove a line to make Kelid ask again for that host.\n")
                fh.writelines(k.line() + "\n" for k in keys)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
