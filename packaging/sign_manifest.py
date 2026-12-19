#!/usr/bin/env python3
"""Maintainer tool for the update manifest (ADR-0027). Run on the offline signing machine, never in CI.

  sign_manifest.py keygen --out root.key            create an Ed25519 key; prints the public key to pin in
                                                    src/kelid/services/update_verify.py (PINNED_KEYS)
  sign_manifest.py sign --key root.key --channel stable --version 0.9.0 --sequence 1 --notes-url URL \
                        [--notes TEXT] [--min-supported 0.8.0] [--days 30] \
                        [--appimage dist/Kelid-0.9.0-x86_64.AppImage ...] [--tag v0.9.0] --out manifest-stable.json

--appimage (repeatable) lists a package for in-app install: its name, size and SHA-256 are read from the file, and its URL is
https://github.com/arefkebriaee/kelid/releases/download/<tag>/<name> (tag defaults to v<version>). Upload the same file to that release.

Upload the output as a release asset named manifest-<channel>.json. Raise --sequence with every signed manifest.
"""
import argparse
import base64
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def keygen(a) -> int:
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)       # refuses to overwrite an existing key
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    print("public key (pin this):", base64.b64encode(pub).decode())
    print("private key written to", a.out, "- keep it offline and back it up")
    return 0


def sign(a) -> int:
    key = serialization.load_pem_private_key(open(a.key, "rb").read(), password=None)
    now = datetime.now(timezone.utc)
    payload = {"schema": 1, "channel": a.channel, "version": a.version, "sequence": a.sequence,
               "published_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
               "expires": (now + timedelta(days=a.days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "notes": a.notes, "notes_url": a.notes_url}
    if a.min_supported:
        payload["min_supported"] = a.min_supported
    if a.appimage:
        tag = a.tag or f"v{a.version}"
        payload["assets"] = []
        for f in a.appimage:
            data = open(f, "rb").read()
            name = os.path.basename(f)
            payload["assets"].append({"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                                      "url": f"https://github.com/arefkebriaee/kelid/releases/download/{tag}/{name}"})
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    env = {"payload": base64.b64encode(raw).decode(), "signature": base64.b64encode(key.sign(raw)).decode()}
    with open(a.out, "w") as fh:
        json.dump(env, fh)
    print("wrote", a.out, "- expires", payload["expires"])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--out", required=True)
    s = sub.add_parser("sign")
    s.add_argument("--key", required=True)
    s.add_argument("--channel", choices=("stable", "beta"), required=True)
    s.add_argument("--version", required=True)
    s.add_argument("--sequence", type=int, required=True)
    s.add_argument("--notes-url", required=True)
    s.add_argument("--notes", default="")
    s.add_argument("--min-supported", default="")
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--appimage", action="append", default=[])
    s.add_argument("--tag", default="")
    s.add_argument("--out", required=True)
    a = ap.parse_args()
    return keygen(a) if a.cmd == "keygen" else sign(a)


if __name__ == "__main__":
    sys.exit(main())
