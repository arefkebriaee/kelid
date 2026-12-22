"""Connection profile model (FR-CONN-001). Qt-free. The password is never stored here."""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field, fields
from typing import Any

from kelid.domain.ssh import SshHop, hops_from_list

ENV_TAGS = ("prod", "stage", "dev", "local", "other")
# design-system env colors (03-design-system.md): prod red, stage amber, dev green
ENV_COLORS = {
    "prod": "#B42318",
    "stage": "#8A4B00",
    "dev": "#116B3A",
    "local": "#4B5262",
    "other": "#4338CA",
}
# ten distinguishable server colors (all dark enough for white text); they include every environment color
SERVER_COLORS = (
    ("Red", "#B42318"), ("Orange", "#C2410C"), ("Amber", "#8A4B00"), ("Green", "#116B3A"), ("Teal", "#0F766E"),
    ("Sky", "#0369A1"), ("Indigo", "#4338CA"), ("Violet", "#6D28D9"), ("Pink", "#BE185D"), ("Gray", "#4B5262"),
)
RESP_MODES = ("auto", "2", "3")


@dataclass
class ConnectionProfile:
    name: str
    host: str = "127.0.0.1"
    port: int = 6379
    db: int = 0
    username: str = ""
    env: str = "local"
    preview_writes: bool = True      # show the command preview before each write (ADR-0024)
    dangerous_commands: list[str] | None = None   # console guard list, one entry per item ("CONFIG SET"); None = the default list (SAFE-010)
    connect_timeout: float = 10.0
    command_timeout: float = 30.0
    color: str = ""  # empty = use the env color
    tls: bool = False
    tls_ca_file: str = ""
    tls_cert_file: str = ""
    tls_key_file: str = ""
    tls_server_name: str = ""
    tls_skip_verify: bool = False
    resp: str = "auto"
    has_password: bool = False
    hidden_dbs: list[int] = field(default_factory=list)   # databases the user chose to hide in the sidebar (a deny-list)
    ssh: list[SshHop] = field(default_factory=list)       # SSH tunnel hops in connection order; empty = connect directly (ADR-0028)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        self.hidden_dbs = sorted({d for d in self.hidden_dbs if isinstance(d, int) and not isinstance(d, bool) and d >= 0}) \
            if isinstance(self.hidden_dbs, list) else []

    def effective_color(self) -> str:
        return self.color or ENV_COLORS.get(self.env, ENV_COLORS["other"])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ConnectionProfile":
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in known}
        values["ssh"] = hops_from_list(values.get("ssh"))      # raises on damage: never silently drop a tunnel
        return cls(**values)
