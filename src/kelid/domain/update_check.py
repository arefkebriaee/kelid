"""Update check rules (ADR-0027): versions, the signed manifest and every check a manifest must pass. No I/O, no Qt.

Envelope (one JSON file per channel): {"payload": base64(JSON bytes), "signature": base64(Ed25519 over those bytes)}.
Payload: schema 1, channel, version, sequence, published_at, expires, notes, notes_url, optional min_supported.
"""
from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Literal
from urllib.parse import urlsplit

CHANNELS = ("stable", "beta")
MAX_ENVELOPE_BYTES = 64 * 1024
MAX_NOTES_CHARS = 2000
NOTES_HOSTS = ("github.com",)               # where the release-notes link may point
ASSET_HOSTS = ("github.com",)               # where a package URL may point (the download then redirects to GitHub's CDN)
MAX_ASSET_BYTES = 400 * 1024 * 1024
MAX_ASSETS = 8
CHECK_INTERVAL_S = 24 * 3600

_ASSET_NAME = re.compile(r"^Kelid-[0-9][0-9A-Za-z.]*-(x86_64|aarch64)\.AppImage$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?$")
_PHASE = {"a": 0, "b": 1, "rc": 2}


class Version:
    """MAJOR.MINOR.PATCH with an optional a/b/rc suffix (0.9.0rc1 < 0.9.0)."""

    def __init__(self, text: str):
        m = _VERSION.match(text.strip()) if isinstance(text, str) else None
        if not m:
            raise ValueError(f"not a version: {text!r}")
        self.text = text.strip()
        phase = _PHASE[m.group(4)] if m.group(4) else 3
        self.key = (int(m.group(1)), int(m.group(2)), int(m.group(3)), phase, int(m.group(5) or 0))

    def __lt__(self, o: "Version") -> bool:
        return self.key < o.key

    def __gt__(self, o: "Version") -> bool:
        return self.key > o.key

    def __eq__(self, o: object) -> bool:
        return isinstance(o, Version) and self.key == o.key

    def __hash__(self) -> int:
        return hash(self.key)

    def __str__(self) -> str:
        return self.text


@dataclass(frozen=True)
class UpdateSettings:
    enabled: bool = False                    # opt-in: off until the user turns it on
    channel: str = "stable"
    last_check: float = 0.0                  # epoch seconds
    skipped_version: str = ""
    highest_sequence: int = 0


@dataclass(frozen=True)
class UpdateAsset:
    """A package named in the signed manifest. Size and sha256 are what the download is checked against."""
    name: str
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    notes: str
    notes_url: str
    sequence: int
    urgent: bool = False                     # the installed version is below min_supported
    assets: tuple[UpdateAsset, ...] = ()     # AppImage packages for in-app install (stage 2); empty = notify only


@dataclass(frozen=True)
class UpdateResult:
    status: Literal["disabled", "up_to_date", "available", "failed"]
    info: UpdateInfo | None = None
    reason: str = ""                          # failed: a short user-facing line
    sequence: int | None = None               # highest sequence this verified manifest proves (to be stored)
    checked_at: float = 0.0


class ManifestError(Exception):
    """A manifest was refused; the message is the user-facing reason, `code` is for the log and tests."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


Verifier = Callable[[bytes, bytes], bool]       # (payload, signature) -> signed by a pinned key?


def _b64(text: object, what: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)  # type: ignore[arg-type]
    except (binascii.Error, ValueError, TypeError):
        raise ManifestError("malformed", f"The update information is malformed ({what}).") from None


def _when(text: object) -> datetime:
    if not isinstance(text, str):
        raise ManifestError("malformed", "The update information is malformed (date).")
    try:
        d = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ManifestError("malformed", "The update information is malformed (date).") from None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _clean_notes(text: object) -> str:
    s = text if isinstance(text, str) else ""
    s = "".join(ch for ch in s if ch == "\n" or ch.isprintable())      # plain text only, no control characters
    return s[:MAX_NOTES_CHARS]


def _notes_url_ok(url: str) -> bool:
    p = urlsplit(url)
    return p.scheme == "https" and (p.hostname or "") in NOTES_HOSTS and not p.username and p.port in (None, 443)


def _asset_url_ok(url: object, name: str) -> bool:
    if not isinstance(url, str):
        return False
    p = urlsplit(url)
    return (p.scheme == "https" and (p.hostname or "") in ASSET_HOSTS and not p.username and p.port in (None, 443)
            and not p.query and not p.fragment and p.path.endswith("/" + name))


def _parse_assets(raw: object) -> tuple[UpdateAsset, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_ASSETS:
        raise ManifestError("malformed", "The update information is malformed (packages).")
    out = []
    for a in raw:
        ok = (isinstance(a, dict) and isinstance(a.get("name"), str) and _ASSET_NAME.match(a["name"])
              and _asset_url_ok(a.get("url"), a["name"]) and isinstance(a.get("size"), int) and not isinstance(a["size"], bool)
              and 0 < a["size"] <= MAX_ASSET_BYTES and isinstance(a.get("sha256"), str) and _SHA256.match(a["sha256"]))
        if not ok:
            raise ManifestError("bad_asset", "The update information lists a package that is not allowed.")
        out.append(UpdateAsset(a["name"], a["url"], a["size"], a["sha256"]))
    return tuple(out)


def evaluate(envelope: bytes, *, verify: Verifier, channel: str, current: str, settings: UpdateSettings,
             now: datetime) -> tuple[UpdateInfo | None, int]:
    """Run every check, in order. Returns (info or None when up to date, sequence to remember). Raises ManifestError."""
    if len(envelope) > MAX_ENVELOPE_BYTES:
        raise ManifestError("too_large", "The update information is too large.")
    try:
        env = json.loads(envelope)
    except ValueError:
        raise ManifestError("malformed", "The update information is malformed.") from None
    if not isinstance(env, dict) or not isinstance(env.get("payload"), str) or not isinstance(env.get("signature"), str):
        raise ManifestError("malformed", "The update information is malformed.")
    payload, sig = _b64(env["payload"], "payload"), _b64(env["signature"], "signature")
    if not verify(payload, sig):
        raise ManifestError("bad_signature", "The update information is not signed by a trusted key.")
    try:
        m = json.loads(payload)
    except ValueError:
        raise ManifestError("malformed", "The update information is malformed.") from None
    if not isinstance(m, dict) or m.get("schema") != 1:
        raise ManifestError("schema", "The update information uses a format this version does not understand.")
    if m.get("channel") != channel:
        raise ManifestError("wrong_channel", "The update information is for a different channel.")
    if _when(m.get("expires")) <= now:
        raise ManifestError("expired", "The update information has expired (stale). Try again later.")
    seq = m.get("sequence")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise ManifestError("malformed", "The update information is malformed (sequence).")
    if seq < settings.highest_sequence:
        raise ManifestError("replay", "The update information is older than one already seen.")
    try:
        latest, installed = Version(m.get("version")), Version(current)
        floor = Version(m["min_supported"]) if m.get("min_supported") else None
    except ValueError:
        raise ManifestError("malformed", "The update information is malformed (version).") from None
    url = m.get("notes_url")
    if not isinstance(url, str) or not _notes_url_ok(url):
        raise ManifestError("bad_url", "The update information points to an address that is not allowed.")
    assets = _parse_assets(m.get("assets"))
    if not latest > installed:
        return None, seq
    return UpdateInfo(str(latest), _clean_notes(m.get("notes")), url, seq,
                      urgent=floor is not None and installed < floor, assets=assets), seq
