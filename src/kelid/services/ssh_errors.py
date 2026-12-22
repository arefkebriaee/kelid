"""SSH failure classes (ADR-0028 point 12, FR-CONN-016). Qt-free and library-free, so the reconnect policy and the
error classifier can use them without importing the SSH library. A message never holds a password or passphrase.
"""
from __future__ import annotations


class SshError(ConnectionError):
    label = "SSH error"
    fatal = False          # True: retrying cannot help and could lock an account or repeat a prompt


class SshUnreachable(SshError):
    label = "SSH host unreachable"


class SshTunnelDropped(SshError):
    label = "SSH tunnel dropped"


class SshForwardRefused(SshError):
    """The SSH server is fine but cannot reach the Redis host (administratively prohibited, wrong address)."""
    label = "SSH server cannot reach Redis"


class SshAuthFailed(SshError):
    label = "SSH authentication failed"
    fatal = True


class SshPassphraseWrong(SshError):
    label = "SSH key passphrase wrong"
    fatal = True


class SshAgentUnavailable(SshError):
    label = "no SSH agent"
    fatal = True


class SshHostKeyRejected(SshError):
    label = "SSH host key not trusted"
    fatal = True


class SshHostKeyChanged(SshError):
    label = "SSH host key changed"
    fatal = True
