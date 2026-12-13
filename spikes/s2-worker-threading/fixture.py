"""Throwaway local servers for S2: a real redis-server on a random high port, plus
black-hole TCP listeners. Everything binds 127.0.0.1 only."""
from __future__ import annotations
import os, random, shutil, socket, subprocess, sys, tempfile, threading, time

S1 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "s1-key-tree")
sys.path.insert(0, S1)


def free_port() -> int:
    for _ in range(50):
        p = random.randint(20000, 60000)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p)); return p
            except OSError:
                continue
    raise RuntimeError("no port")


class RedisServer:
    def __init__(self):
        self.port = free_port()
        self.dir = tempfile.mkdtemp(prefix="s2_redis_")
        self.proc = subprocess.Popen(
            ["redis-server", "--port", str(self.port), "--bind", "127.0.0.1", "--save", "", "--appendonly", "no",
             "--dir", self.dir, "--protected-mode", "no", "--loglevel", "warning"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        import redis
        for _ in range(100):
            try:
                redis.Redis("127.0.0.1", self.port).ping(); break
            except Exception:
                time.sleep(0.05)

    def client(self, **kw):
        import redis
        return redis.Redis("127.0.0.1", self.port, **kw)

    def fill(self, n: int):
        from keygen import gen_chunks
        r = self.client()
        for ch in gen_chunks(n, 10_000):
            p = r.pipeline(transaction=False)
            for k in ch:
                p.set(k, b"v")
            p.execute()

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except Exception:
            self.proc.kill()
        shutil.rmtree(self.dir, ignore_errors=True)


class BlackHole:
    """Accepts TCP connections and never replies (commands hang forever)."""
    def __init__(self):
        self.srv = socket.socket(); self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0)); self.srv.listen(16); self.port = self.srv.getsockname()[1]
        self.conns = []; self.stop_flag = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        self.srv.settimeout(0.2)
        while not self.stop_flag:
            try:
                c, _ = self.srv.accept(); self.conns.append(c)
            except (socket.timeout, OSError):
                pass

    def close(self):
        self.stop_flag = True
        for c in self.conns:
            try: c.close()
            except Exception: pass
        self.srv.close()


class ConnectHole:
    """Listener whose accept queue is full: further connect() calls hang (SYN dropped)."""
    def __init__(self):
        self.srv = socket.socket(); self.srv.bind(("127.0.0.1", 0)); self.srv.listen(0)
        self.port = self.srv.getsockname()[1]; self.fillers = []
        for _ in range(3):   # backlog 0 -> 1 pending; extra connects are the fillers
            s = socket.socket(); s.setblocking(False)
            try: s.connect(("127.0.0.1", self.port))
            except BlockingIOError: pass
            self.fillers.append(s)
        time.sleep(0.2)

    def close(self):
        for s in self.fillers: s.close()
        self.srv.close()
