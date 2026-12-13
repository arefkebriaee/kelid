"""Fill a Redis DB with synthetic keys via pipelined SET.
usage: fill_redis.py PORT DB N   (host is always 127.0.0.1)"""
import sys, time, redis
from keygen import gen_chunks

port, db, n = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
r = redis.Redis("127.0.0.1", port, db=db)
t = time.time()
for ch in gen_chunks(n, 10_000):
    p = r.pipeline(transaction=False)
    for k in ch:
        p.set(k, b"v")
    p.execute()
print(f"db{db}: filled {r.dbsize()} keys in {time.time()-t:.1f}s")
