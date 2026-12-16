"""A console command as a shell line for ``redis-cli`` (copy-as-redis-cli, FR-CLI-010). Pure.

The password is never in it (a secret argument is masked, and no -a is written): the owner supplies it with REDISCLI_AUTH.
Plain commands become ``redis-cli -h host SET k 'a b'``; any argument with a control character or invalid UTF-8 goes through
stdin instead, where redis-cli parses the escaped line itself, so every byte survives.
"""
from __future__ import annotations

import shlex

from kelid.domain.cli_parser import join_args
from kelid.domain.command_log import mask_args
from kelid.domain.profile import ConnectionProfile


def _plain(args: list[bytes]) -> bool:
    for a in args:
        try:
            text = a.decode("utf-8")
        except UnicodeDecodeError:
            return False
        if any(ord(c) < 0x20 or ord(c) == 0x7F for c in text):
            return False
    return True


def redis_cli_line(profile: ConnectionProfile, args: list[bytes], db: int | None = None) -> str:
    opts = ["redis-cli", "-h", shlex.quote(profile.host), "-p", str(profile.port)]
    if profile.username:
        opts += ["--user", shlex.quote(profile.username)]
    if profile.tls:
        opts.append("--tls")
        if profile.tls_ca_file:
            opts += ["--cacert", shlex.quote(profile.tls_ca_file)]
    n = profile.db if db is None else db
    if n:
        opts += ["-n", str(n)]
    safe = mask_args(list(args))
    if _plain(safe):
        return " ".join(opts + [shlex.quote(a.decode("utf-8")) for a in safe])
    return f"printf '%s\\n' {shlex.quote(join_args(safe))} | " + " ".join(opts)
