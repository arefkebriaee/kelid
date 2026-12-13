"""Pinned Lua scripts for compare-and-set writes (ADR-0020). The bodies live here; a test pins their SHA-1.

Only these exact bodies may be sent with EVAL / EVALSHA (see CommandGate.pinned_scripts). Lua strings are
8-bit clean, so the bytes compared and written are exactly the bytes the user loaded and edited.
"""
from __future__ import annotations

import hashlib

# KEYS[1] = key; ARGV[1] = sha1 hex of the value the user loaded; ARGV[2] = the new value.
# Replies {"ok"} | {"missing"} | {"wrongtype", type} | {"conflict", current}. KEEPTTL needs Redis 6.0 / Valkey.
SET_STRING_CAS = b"""
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'string' then return {'wrongtype', t} end
local cur = redis.call('GET', KEYS[1])
if redis.sha1hex(cur) ~= ARGV[1] then return {'conflict', cur} end
redis.call('SET', KEYS[1], ARGV[2], 'KEEPTTL')
return {'ok'}
"""

SCRIPTS: dict[str, bytes] = {"set_string_cas": SET_STRING_CAS}


def sha1(body: bytes) -> str:
    return hashlib.sha1(body).hexdigest()


def digests() -> frozenset[str]:
    return frozenset(sha1(b) for b in SCRIPTS.values())


def body_for(sha: str) -> bytes | None:
    for b in SCRIPTS.values():
        if sha1(b) == sha:
            return b
    return None
