"""Paced PUBLISH flood: python publisher.py PORT RATE SECS -> prints {"published": n}.  127.0.0.1 only."""
import json, sys, time, redis
port, rate, secs = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
r = redis.Redis("127.0.0.1", port)
payload = b"x" * 64
t0 = time.perf_counter(); sent = 0
while True:
    el = time.perf_counter() - t0
    if el >= secs:
        break
    due = int(el * rate) - sent
    if due > 0:
        p = r.pipeline(transaction=False)
        for _ in range(min(due, 2000)):
            p.publish("s2:flood", payload)
        p.execute(); sent += min(due, 2000)
    else:
        time.sleep(0.001)
print(json.dumps({"published": sent}))
