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

# ---- sets and sorted sets (R2-D1). Same reply vocabulary as the hash scripts. -----------------------
# KEYS[1] = set; ARGV[1] = member. Replies {"ok"} | {"missing"} | {"wrongtype", type} | {"present"}.
SET_ADD = b"""
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'set' then return {'wrongtype', t} end
if redis.call('SADD', KEYS[1], ARGV[1]) == 0 then return {'present'} end
return {'ok'}
"""

# KEYS[1] = set; ARGV[1] = member. Reply {"ok", members left} (0 = the key is gone) | {"fieldgone"} | ...
SET_REM = b"""
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'set' then return {'wrongtype', t} end
if redis.call('SREM', KEYS[1], ARGV[1]) == 0 then return {'fieldgone'} end
return {'ok', redis.call('SCARD', KEYS[1])}
"""

# KEYS[1] = zset; ARGV[1] = member; ARGV[2] = score. A member that exists is a conflict (reply carries its score).
ZSET_ADD = b"""
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'zset' then return {'wrongtype', t} end
local cur = redis.call('ZSCORE', KEYS[1], ARGV[1])
if cur then return {'conflict', cur} end
redis.call('ZADD', KEYS[1], ARGV[2], ARGV[1])
return {'ok'}
"""

# KEYS[1] = zset; ARGV[1] = member; ARGV[2] = the score the user loaded; ARGV[3] = new score. Scores compare as
# numbers (the server prints them with its own rules). ZADD without flags keeps the key's TTL.
ZSET_SET_SCORE = b"""
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'zset' then return {'wrongtype', t} end
local cur = redis.call('ZSCORE', KEYS[1], ARGV[1])
if not cur then return {'fieldgone'} end
if tonumber(cur) ~= tonumber(ARGV[2]) then return {'conflict', cur} end
redis.call('ZADD', KEYS[1], ARGV[3], ARGV[1])
return {'ok'}
"""

# KEYS[1] = zset; ARGV[1] = member; ARGV[2] = loaded score. Reply {"ok", members left}.
ZSET_REM = b"""
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'zset' then return {'wrongtype', t} end
local cur = redis.call('ZSCORE', KEYS[1], ARGV[1])
if not cur then return {'fieldgone'} end
if tonumber(cur) ~= tonumber(ARGV[2]) then return {'conflict', cur} end
redis.call('ZREM', KEYS[1], ARGV[1])
return {'ok', redis.call('ZCARD', KEYS[1])}
"""

# KEYS[1] = new key; ARGV[1] = ttl in ms or ''; ARGV[2..] = members (set) or score, member pairs (zset).
CREATE_SET = b"""
if redis.call('EXISTS', KEYS[1]) == 1 then return {'exists'} end
redis.call('SADD', KEYS[1], unpack(ARGV, 2))
if ARGV[1] ~= '' then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
return {'ok'}
"""

CREATE_ZSET = b"""
if redis.call('EXISTS', KEYS[1]) == 1 then return {'exists'} end
redis.call('ZADD', KEYS[1], unpack(ARGV, 2))
if ARGV[1] ~= '' then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
return {'ok'}
"""

# ---- lists (R2-D2). Indexes shift under concurrent pushes, so every edit by index also pins the length the
# user loaded: a changed length replies {"changed", length} and nothing is written. The element at the index must
# also still equal the loaded one (sha1). Removal and insert use a temporary unique marker (ARGV token), set and
# removed inside the same script, so equal values elsewhere in the list are never touched.
_LIST_GUARD = """
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'list' then return {'wrongtype', t} end
local n = redis.call('LLEN', KEYS[1])
if n ~= tonumber(ARGV[2]) then return {'changed', n} end
local cur = redis.call('LINDEX', KEYS[1], ARGV[1])
if not cur then return {'changed', n} end
if redis.sha1hex(cur) ~= ARGV[3] then return {'conflict', cur} end
"""

# ARGV: index, loaded length, sha1 hex of the loaded element, new value.
LIST_SET = (_LIST_GUARD + """
redis.call('LSET', KEYS[1], ARGV[1], ARGV[4])
return {'ok'}
""").encode()

# ARGV: index, loaded length, sha1 hex of the loaded element, marker. Reply {"ok", elements left}.
LIST_REMOVE = (_LIST_GUARD + """
redis.call('LSET', KEYS[1], ARGV[1], ARGV[4])
redis.call('LREM', KEYS[1], 1, ARGV[4])
return {'ok', redis.call('LLEN', KEYS[1])}
""").encode()

# ARGV: index, loaded length, sha1 hex of the loaded element, 'before' | 'after', marker, new value.
LIST_INSERT = (_LIST_GUARD + """
redis.call('LSET', KEYS[1], ARGV[1], ARGV[5])
redis.call('LINSERT', KEYS[1], ARGV[4], ARGV[5], ARGV[6])
local pos = tonumber(ARGV[1])
if ARGV[4] == 'before' then pos = pos + 1 end
redis.call('LSET', KEYS[1], pos, cur)
return {'ok'}
""").encode()

# KEYS[1] = list; ARGV[1] = 'head' | 'tail'; ARGV[2] = value. A missing key is never re-created by a push.
LIST_PUSH = b"""
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'list' then return {'wrongtype', t} end
if ARGV[1] == 'head' then redis.call('LPUSH', KEYS[1], ARGV[2]) else redis.call('RPUSH', KEYS[1], ARGV[2]) end
return {'ok'}
"""

CREATE_LIST = b"""
if redis.call('EXISTS', KEYS[1]) == 1 then return {'exists'} end
redis.call('RPUSH', KEYS[1], unpack(ARGV, 2))
if ARGV[1] ~= '' then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
return {'ok'}
"""

# ---- key operations (R2-A rest). ARGV[1] is the type the user saw: a key replaced by another type is refused. ----
_KEY_GUARD = """
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= ARGV[1] then return {'wrongtype', t} end
"""

KEY_UNLINK = (_KEY_GUARD + """
redis.call('UNLINK', KEYS[1])
return {'ok'}
""").encode()

# KEYS[1] = source, KEYS[2] = new name; ARGV[2] = 'nx' (refuse if the name is taken) | 'overwrite'. RENAME keeps the TTL.
KEY_RENAME = (_KEY_GUARD + """
if ARGV[2] == 'nx' and redis.call('EXISTS', KEYS[2]) == 1 then return {'exists'} end
redis.call('RENAME', KEYS[1], KEYS[2])
return {'ok'}
""").encode()

# ARGV[2] = 'persist' | 'in' (ms from now) | 'at' (unix ms); ARGV[3] = the milliseconds.
KEY_TTL = (_KEY_GUARD + """
if ARGV[2] == 'persist' then redis.call('PERSIST', KEYS[1])
elseif ARGV[2] == 'in' then redis.call('PEXPIRE', KEYS[1], ARGV[3])
else redis.call('PEXPIREAT', KEYS[1], ARGV[3]) end
return {'ok'}
""").encode()

# KEYS[1] = source, KEYS[2] = copy; ARGV[2] = 'nx' | 'overwrite'; ARGV[3] = 'keep' (the copy gets the TTL) | 'drop'.
# COPY where the server has it (6.2 and later, Valkey), otherwise DUMP + RESTORE (FR-KEY-018).
KEY_COPY = (_KEY_GUARD + """
if ARGV[2] == 'nx' and redis.call('EXISTS', KEYS[2]) == 1 then return {'exists'} end
local copied = pcall(redis.call, 'COPY', KEYS[1], KEYS[2], 'REPLACE')
if not copied then
  local pttl = redis.call('PTTL', KEYS[1])
  local payload = redis.call('DUMP', KEYS[1])
  if not payload then return {'missing'} end
  redis.call('RESTORE', KEYS[2], pttl > 0 and pttl or 0, payload, 'REPLACE')
end
if ARGV[3] == 'drop' then redis.call('PERSIST', KEYS[2]) end
return {'ok'}
""").encode()

# KEYS = a batch of keys; ARGV[i] = the type the user saw for KEYS[i]. A key that is gone is counted, a key that is
# now another type is left alone. Reply {'ok', deleted, gone, changed} (FR-KEY-019, -020).
KEYS_UNLINK = b"""
local deleted, gone, changed = 0, 0, 0
for i, k in ipairs(KEYS) do
  local t = redis.call('TYPE', k).ok
  if t == 'none' then gone = gone + 1
  elseif t ~= ARGV[i] then changed = changed + 1
  else redis.call('UNLINK', k); deleted = deleted + 1 end
end
return {'ok', deleted, gone, changed}
"""

# KEYS[1] = stream; ARGV[1] = group; ARGV[2..] = id, consumer, deliveries triples. XACK ignores ownership, so an entry
# that was claimed or redelivered since it was listed is left alone. Reply {"ok", acked, asked} | {"missing"} |
# {"wrongtype", type} | {"nogroup"}. replicate_commands is for Redis 6.2, where XPENDING counts as non-deterministic.
STREAM_ACK = b"""
if redis.replicate_commands then redis.replicate_commands() end
local t = redis.call('TYPE', KEYS[1]).ok
if t == 'none' then return {'missing'} end
if t ~= 'stream' then return {'wrongtype', t} end
local acked, asked = 0, 0
for i = 2, #ARGV, 3 do
  local r = redis.pcall('XPENDING', KEYS[1], ARGV[1], ARGV[i], ARGV[i], 1)
  if r.err then
    if string.find(r.err, 'NOGROUP') then return {'nogroup'} end
    return redis.error_reply(r.err)
  end
  asked = asked + 1
  if #r == 1 and r[1][2] == ARGV[i + 1] and r[1][4] == tonumber(ARGV[i + 2]) then
    acked = acked + redis.call('XACK', KEYS[1], ARGV[1], ARGV[i])
  end
end
return {'ok', acked, asked}
"""

SCRIPTS: dict[str, bytes] = {"stream_ack": STREAM_ACK, "set_string_cas": SET_STRING_CAS, "hash_set_field": HASH_SET_FIELD,
                             "hash_del_field": HASH_DEL_FIELD, "create_hash": CREATE_HASH,
                             "set_add": SET_ADD, "set_rem": SET_REM, "zset_add": ZSET_ADD,
                             "zset_set_score": ZSET_SET_SCORE, "zset_rem": ZSET_REM,
                             "create_set": CREATE_SET, "create_zset": CREATE_ZSET,
                             "list_set": LIST_SET, "list_remove": LIST_REMOVE, "list_insert": LIST_INSERT,
                             "list_push": LIST_PUSH, "create_list": CREATE_LIST,
                             "key_unlink": KEY_UNLINK, "key_rename": KEY_RENAME, "key_ttl": KEY_TTL,
                             "key_copy": KEY_COPY, "keys_unlink": KEYS_UNLINK}


def sha1(body: bytes) -> str:
    return hashlib.sha1(body).hexdigest()


def digests() -> frozenset[str]:
    return frozenset(sha1(b) for b in SCRIPTS.values())


def body_for(sha: str) -> bytes | None:
    for b in SCRIPTS.values():
        if sha1(b) == sha:
            return b
    return None
