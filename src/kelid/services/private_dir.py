"""Kelid's own folders are readable by the current user only (NFR-SEC-007)."""
from __future__ import annotations

import os
from pathlib import Path


def ensure_private_dir(path: Path) -> None:
    """Create `path` as 0700, or tighten it if an older version created it more open. Never fatal."""
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name == "posix" and path.stat().st_mode & 0o077:
            path.chmod(0o700)
    except OSError:
        pass                              # the next write reports the real problem
