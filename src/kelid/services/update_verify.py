"""Ed25519 verification against the keys pinned in the app (ADR-0027). The private key is never in the repo or in CI."""
from __future__ import annotations

import base64

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

# Base64 raw public keys: the root key signs manifests, the backup key is the rotation/revocation fallback (ADR-0027).
# Generated 2026-12-19 with packaging/sign_manifest.py keygen. The private halves are never in this repo or in CI.
PINNED_KEYS: tuple[str, ...] = (
    "2KcOZOMvrukxFgLdi6qAhAmcKt3mR22EWzTeG//2UC4=",     # root
    "+m3vwzSo0VyeCmUD8PT0b6t59pczUIe2XCtl83tb0tM=",     # backup
)


class PinnedKeyVerifier:
    def __init__(self, keys_b64: tuple[str, ...] | list[str]):
        self._keys = [Ed25519PublicKey.from_public_bytes(base64.b64decode(k, validate=True)) for k in keys_b64]

    @property
    def configured(self) -> bool:
        return bool(self._keys)

    def __call__(self, payload: bytes, signature: bytes) -> bool:
        for k in self._keys:
            try:
                k.verify(signature, payload)
                return True
            except InvalidSignature:
                continue
        return False
