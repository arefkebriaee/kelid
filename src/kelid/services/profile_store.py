"""JSON profile storage. No secrets are written here."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from kelid.domain.profile import ConnectionProfile


def default_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "kelid" / "profiles.json"


SUPPORTED_VERSION = 2      # 1 = no SSH hops anywhere; 2 = at least one profile has hops (ADR-0028)


class ProfileStoreError(OSError):      # an OSError, so the existing "could not read or save" paths show the message
    """The profile file cannot be read safely."""


class ProfileStore:
    def __init__(self, path: Path | None = None):
        self.path = path or default_path()

    def load(self) -> list[ConnectionProfile]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        version = data.get("version", 1)
        if not isinstance(version, int) or version > SUPPORTED_VERSION:
            # a newer Kelid wrote this file: reading it could drop settings such as an SSH tunnel and connect around it
            raise ProfileStoreError(f"{self.path} was written by a newer Kelid (file version {version}). Update Kelid to open it.")
        return [ConnectionProfile.from_dict(d) for d in data.get("profiles", [])]

    def save_all(self, profiles: list[ConnectionProfile]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        version = 2 if any(p.ssh for p in profiles) else 1
        payload = {"version": version, "profiles": [p.to_dict() for p in profiles]}
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def upsert(self, profile: ConnectionProfile) -> None:
        items = self.load()
        for i, p in enumerate(items):
            if p.id == profile.id:
                items[i] = profile
                break
        else:
            items.append(profile)
        self.save_all(items)

    def remove(self, profile_id: str) -> None:
        self.save_all([p for p in self.load() if p.id != profile_id])
