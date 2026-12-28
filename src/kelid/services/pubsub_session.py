"""The Pub/Sub tool's own connection and reader thread (FR-PUB-001, -005). Only this thread touches the socket.

redis-py's PubSub is not used on purpose: it reconnects and resubscribes by itself, so lost messages would go unseen.
Here a lost connection ends the run, leaves a gap marker in the inbox and is never retried without the user asking.
The connection sends SUBSCRIBE, PSUBSCRIBE, their opposites and PING only (command_gate.PubSubGate)."""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from kelid.domain.profile import ConnectionProfile
from kelid.domain.pubsub import CHANNEL, Inbox, message
from kelid.services.client_factory import make_client
from kelid.services.command_gate import PubSubGate
from kelid.services.connection_tester import classify_error

GAP_TEXT = "Connection lost here: an unknown number of messages were not received."
PING_EVERY = 30.0
_VERBS = {(CHANNEL, True): "SUBSCRIBE", (CHANNEL, False): "UNSUBSCRIBE",
          ("pattern", True): "PSUBSCRIBE", ("pattern", False): "PUNSUBSCRIBE"}
_CONFIRM = {b"subscribe": CHANNEL, b"psubscribe": "pattern"}


@dataclass(frozen=True)
class Event:
    what: str                      # connected | subscribed | refused | failed | lost
    kind: str = ""                 # channel | pattern
    name: bytes = b""
    text: str = ""


class _Observer:
    def __init__(self, log):
        self._log = log
        self.guard = PubSubGate()
        self.fire_and_forget = False       # set once connected: the handshake is still paired with its replies

    def begin(self, args):
        return self._log.begin(args)

    def end(self, token, ok, error=""):
        self._log.end(token, ok, error)

    def sent(self, token):
        self._log.sent(token)

    def blocked(self, args, reason):
        self._log.blocked(args, reason)


class _Run:
    def __init__(self):
        self.commands: deque = deque()
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None


class PubSubSession:
    def __init__(self, profile: ConnectionProfile, password_provider: Callable[[], str | None], log, inbox: Inbox,
                 protocol_provider: Callable[[], int | None] = lambda: None,
                 endpoint_provider: Callable[[], tuple[str, int] | None] | None = None,
                 opener=make_client, ping_every: float = PING_EVERY):
        self.profile, self._password, self._log, self.inbox = profile, password_provider, log, inbox
        self._protocol, self._endpoint_provider = protocol_provider, endpoint_provider
        self._opener, self._ping_every = opener, ping_every
        self._events: deque[Event] = deque()
        self._lock = threading.Lock()
        self._run_state: _Run | None = None
        self._closed = False

    # ---- called from the UI thread; nothing here waits for the network ----------------------------
    def subscribe(self, kind: str, name: bytes) -> None:
        self._send(_VERBS[(kind, True)], kind, name)

    def unsubscribe(self, kind: str, name: bytes) -> None:
        with self._lock:
            run = self._run_state
            if run is not None and not run.stop.is_set():
                run.commands.append((_VERBS[(kind, False)], kind, name))

    def events(self) -> list[Event]:
        out = []
        while self._events:
            out.append(self._events.popleft())
        return out

    def stop(self) -> None:
        """Ask the reader to close its connection. Returns at once."""
        with self._lock:
            self._closed = True
            if self._run_state is not None:
                self._run_state.stop.set()

    def join(self, timeout: float = 2.0) -> bool:
        run = self._run_state
        if run is None or run.thread is None:
            return True
        run.thread.join(timeout)
        return not run.thread.is_alive()

    def _send(self, verb: str, kind: str, name: bytes) -> None:
        with self._lock:
            if self._closed:
                return
            run = self._run_state
            if run is None or run.stop.is_set():
                run = self._run_state = _Run()
                run.thread = threading.Thread(target=self._reader, args=(run,), daemon=True,
                                              name=f"kelid-pubsub-{self.profile.name[:12]}")
                run.commands.append((verb, kind, name))
                run.thread.start()
            else:
                run.commands.append((verb, kind, name))

    # ---- reader thread ------------------------------------------------------------------------------
    def _connect(self):
        endpoint = None
        if self.profile.ssh:
            # never dial the Redis host around the tunnel
            endpoint = self._endpoint_provider() if self._endpoint_provider else None
            if endpoint is None:
                raise ConnectionError("the SSH tunnel is not open. Reconnect the server in the main window")
        password = self._password()
        self._log.add_secret(password)
        self._log.marker(f"-- pub/sub connection  {self.profile.host}:{self.profile.port}")
        observer = _Observer(self._log)
        protocol = self._protocol()
        client = self._opener(self.profile, password, protocol, observer, endpoint)
        try:
            conn = client.connection_pool.get_connection()
        except BaseException:
            client.close()
            raise
        observer.fire_and_forget = True
        return client, conn, str(getattr(conn, "protocol", protocol)) == "3"

    def _reader(self, run: _Run) -> None:
        import redis

        try:
            client, conn, resp3 = self._connect()
        except BaseException as exc:
            run.stop.set()
            why = str(exc) if self.profile.ssh and isinstance(exc, ConnectionError) else classify_error(exc)[1]
            self._events.append(Event("failed", text=f"Could not connect: {why}"))
            return
        self._events.append(Event("connected"))
        pending: deque = deque()           # commands awaiting their confirmation or error, in order
        subscribed = 0
        last_rx = time.monotonic()
        ping_at = 0.0
        may_ping = True
        try:
            while not run.stop.is_set():
                while run.commands:
                    verb, kind, name = run.commands.popleft()
                    conn.send_command(verb, name, check_health=False)
                    pending.append((verb, kind, name))
                if not conn.can_read(0.1):
                    now = time.monotonic()
                    if ping_at:
                        if now - ping_at > self.profile.command_timeout:
                            raise ConnectionError("the server stopped answering")
                    elif may_ping and now - last_rx > self._ping_every:
                        conn.send_command("PING", check_health=False)
                        pending.append(("PING", "", b""))
                        ping_at = now
                    continue
                try:
                    frame = conn.read_response(timeout=0.2, disconnect_on_error=False,
                                               **({"push_request": True} if resp3 else {}))
                except redis.exceptions.TimeoutError:
                    continue               # part of a frame: the rest is still on its way
                except redis.exceptions.ResponseError as exc:
                    verb, kind, name = pending.popleft() if pending else ("", "", b"")
                    last_rx, ping_at = time.monotonic(), 0.0
                    if verb == "PING":
                        may_ping = False   # this user may not PING
                    else:
                        self._events.append(Event("refused", kind, name, str(exc)))
                    continue
                last_rx, ping_at = time.monotonic(), 0.0
                if not isinstance(frame, (list, tuple)) or not frame:
                    if pending and pending[0][0] == "PING":
                        pending.popleft()  # RESP3 answers PING with a plain string
                    continue
                head = bytes(frame[0]).lower()
                if head == b"message":
                    self.inbox.put(message(frame[1], frame[2]))
                elif head == b"pmessage":
                    self.inbox.put(message(frame[2], frame[3], pattern=frame[1]))
                else:
                    if pending:
                        pending.popleft()
                    if head in _CONFIRM:
                        subscribed += 1
                        self._events.append(Event("subscribed", _CONFIRM[head], frame[1]))
                    elif head in (b"unsubscribe", b"punsubscribe"):
                        subscribed = max(subscribed - 1, 0)
        except BaseException as exc:
            if not run.stop.is_set():
                run.stop.set()
                if subscribed:
                    self.inbox.mark(GAP_TEXT)
                self._events.append(Event("lost", text=classify_error(exc)[1]))
        finally:
            run.stop.set()
            try:
                conn.disconnect()
                client.close()
            except Exception:
                pass
