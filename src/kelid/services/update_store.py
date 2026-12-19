"""update.json next to profiles.json: the opt-in switch, channel and check bookkeeping. No secrets."""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, replace
from pathlib import Path

from kelid.domain.update_check import CHANNELS, UpdateSettings


class UpdateStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> UpdateSettings:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return UpdateSettings()
        if not isinstance(d, dict):
            return UpdateSettings()
        base = UpdateSettings()
        return UpdateSettings(
            enabled=d.get("enabled") is True,
            channel=d["channel"] if d.get("channel") in CHANNELS else base.channel,
            last_check=float(d["last_check"]) if isinstance(d.get("last_check"), (int, float)) else 0.0,
            skipped_version=d["skipped_version"] if isinstance(d.get("skipped_version"), str) else "",
            highest_sequence=d["highest_sequence"] if isinstance(d.get("highest_sequence"), int) else 0)

    def update(self, **changes) -> UpdateSettings:
        s = replace(self.load(), **changes)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(asdict(s), fh, indent=2)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return s
