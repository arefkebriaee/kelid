"""Run a function off the UI thread and deliver the result on the UI thread."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _Bridge(QObject):
    done = Signal(object)


class _Job(QRunnable):
    def __init__(self, fn: Callable[[], object], bridge: _Bridge):
        super().__init__()
        self._fn, self._bridge = fn, bridge

    def run(self) -> None:
        try:
            result: object = self._fn()
        except Exception as exc:  # delivered to the presenter as a value
            result = exc
        self._bridge.done.emit(result)


class QtAsync:
    def __init__(self) -> None:
        self._pool = QThreadPool()
        self._keep: set[_Bridge] = set()

    def __call__(self, fn: Callable[[], object], on_done: Callable[[object], None]) -> None:
        bridge = _Bridge()
        self._keep.add(bridge)

        def finish(result: object) -> None:
            self._keep.discard(bridge)
            on_done(result)

        bridge.done.connect(finish)  # bridge lives in the UI thread, so this is queued
        self._pool.start(_Job(fn, bridge))


class QtWatch:
    """Deliver a concurrent Future's outcome on the UI thread: on_done(result_or_exception)."""

    def __init__(self) -> None:
        self._keep: set[_Bridge] = set()

    def __call__(self, future, on_done: Callable[[object], None]) -> None:
        bridge = _Bridge()
        self._keep.add(bridge)

        def finish(result: object) -> None:
            self._keep.discard(bridge)
            on_done(result)

        bridge.done.connect(finish)

        def relay(f) -> None:
            exc = f.exception()
            bridge.done.emit(exc if exc is not None else f.result())

        future.add_done_callback(relay)  # runs on the session thread; the signal is queued to the UI


class QtScheduler:
    """Run a callable on the UI thread after a delay. post_delayed may be called from any thread."""

    class _Relay(QObject):
        call = Signal(int, object)

        def __init__(self) -> None:
            super().__init__()
            self.call.connect(self._run)       # created in the UI thread: delivery is queued to it

        def _run(self, ms: int, fn) -> None:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(ms, fn)

    def __init__(self) -> None:
        self._relay = QtScheduler._Relay()

    def post_delayed(self, ms: int, fn: Callable[[], None]) -> None:
        self._relay.call.emit(ms, fn)
