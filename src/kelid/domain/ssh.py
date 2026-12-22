"""SSH hop model (ADR-0028). Qt-free. A hop never holds a secret: the password or key passphrase is in the keyring."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any

SSH_AUTHS = ("key", "agent", "password")
SSH_DEFAULT_PORT = 22
MAX_HOPS = 4        # a longer jump chain is refused (ADR-0028 point 7)


@dataclass
class SshHop:
    host: str
    user: str = ""
    port: int = SSH_DEFAULT_PORT
    auth: str = "key"          # key | agent | password; key and agent are the safe defaults
    key_path: str = ""         # a path only, Kelid never copies key material
    has_secret: bool = False   # a password or key passphrase is saved in the keyring (never its value)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> "SshHop":
        """Strict on purpose: a damaged hop must stop the load, because dropping it would bypass the tunnel."""
        if not isinstance(data, dict):
            raise ValueError("an SSH hop must be an object")
        known = {f.name for f in fields(cls)}
        hop = cls(**{k: v for k, v in data.items() if k in known})
        hop.validate()
        return hop

    def validate(self) -> None:
        if not isinstance(self.host, str) or not self.host.strip():
            raise ValueError("an SSH hop needs a host")
        if not isinstance(self.user, str) or not isinstance(self.key_path, str):
            raise ValueError("SSH user and key path must be text")
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not 1 <= self.port <= 65535:
            raise ValueError("SSH port must be a number from 1 to 65535")
        if self.auth not in SSH_AUTHS:
            raise ValueError(f"unknown SSH auth method: {self.auth!r}")


def hops_from_list(value: Any) -> list[SshHop]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("ssh must be a list of hops")
    if len(value) > MAX_HOPS:
        raise ValueError(f"an SSH chain is limited to {MAX_HOPS} hops")
    hops = [SshHop.from_dict(h) for h in value]
    seen = [(h.host.strip().lower(), h.port) for h in hops]
    if len(set(seen)) != len(seen):
        raise ValueError("the SSH chain visits the same server twice")
    return hops


def secret_key(profile_id: str, index: int) -> str:
    """Keyring entry of a hop's secret: its password (password auth) or its key passphrase (key auth)."""
    return f"{profile_id}:ssh:{index}"
