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

# KEYS[1] = hash; ARGV[1] = 'add' | 'edit'; ARGV[2] = field; ARGV[3] = sha1 hex of the loaded value ('' for add);
# ARGV[4] = new value. Replies {"ok"} | {"missing"} | {"wrongtype", type} | {"fieldgone"} | {"conflict", current}.
# HSET never touches the key's TTL, and no other field is read or written (FR-HSH-002, -005).
HASH_SET_FIELD = b"""
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'hash' then return {'wrongtype', t} end
local cur = redis.call('HGET', KEYS[1], ARGV[2])
if ARGV[1] == 'add' then
  if cur then return {'conflict', cur} end
else
  if not cur then return {'fieldgone'} end
  if redis.sha1hex(cur) ~= ARGV[3] then return {'conflict', cur} end
end
redis.call('HSET', KEYS[1], ARGV[2], ARGV[4])
return {'ok'}
"""

# KEYS[1] = hash; ARGV[1] = field; ARGV[2] = sha1 hex of the loaded value. Reply {"ok", fields left} (0 = the key is gone).
HASH_DEL_FIELD = b"""
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'hash' then return {'wrongtype', t} end
local cur = redis.call('HGET', KEYS[1], ARGV[1])
if not cur then return {'fieldgone'} end
if redis.sha1hex(cur) ~= ARGV[2] then return {'conflict', cur} end
redis.call('HDEL', KEYS[1], ARGV[1])
return {'ok', redis.call('HLEN', KEYS[1])}
"""

# KEYS[1] = new key; ARGV[1] = ttl in ms or ''; ARGV[2..] = field, value pairs. Creates the whole hash or nothing.
CREATE_HASH = b"""
if redis.call('EXISTS', KEYS[1]) == 1 then return {'exists'} end
redis.call('HSET', KEYS[1], unpack(ARGV, 2))
if ARGV[1] ~= '' then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
return {'ok'}
"""

SCRIPTS: dict[str, bytes] = {"set_string_cas": SET_STRING_CAS, "hash_set_field": HASH_SET_FIELD,
                             "hash_del_field": HASH_DEL_FIELD, "create_hash": CREATE_HASH}


def sha1(body: bytes) -> str:
    return hashlib.sha1(body).hexdigest()


def digests() -> frozenset[str]:
    return frozenset(sha1(b) for b in SCRIPTS.values())


def body_for(sha: str) -> bytes | None:
    for b in SCRIPTS.values():
        if sha1(b) == sha:
            return b
    return None
