"""Password storage in the OS keychain (NFR-SEC-001)."""
from __future__ import annotations

from typing import Protocol

SERVICE = "kelid"


class SecretStoreError(Exception):
    pass


class SecretStore(Protocol):
    def get(self, profile_id: str) -> str | None: ...
    def set(self, profile_id: str, secret: str) -> None: ...
    def delete(self, profile_id: str) -> None: ...


class KeyringSecretStore:
    def get(self, profile_id: str) -> str | None:
        import keyring
        try:
            return keyring.get_password(SERVICE, profile_id)
        except Exception as exc:
            raise SecretStoreError(f"Keychain unavailable: {exc}") from exc

    def set(self, profile_id: str, secret: str) -> None:
        import keyring
        try:
            keyring.set_password(SERVICE, profile_id, secret)
        except Exception as exc:
            raise SecretStoreError(f"Could not save the password to the keychain: {exc}") from exc

    def delete(self, profile_id: str) -> None:
        import keyring
        try:
            keyring.delete_password(SERVICE, profile_id)
        except keyring.errors.PasswordDeleteError:
            pass
        except Exception as exc:
            raise SecretStoreError(f"Keychain unavailable: {exc}") from exc
