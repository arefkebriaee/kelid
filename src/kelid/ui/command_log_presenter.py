"""Presenter for a server's command log drawer. Never touches widgets (FR-LOG-001, -005)."""
from __future__ import annotations

import time
from typing import Callable, Protocol

from kelid.domain.command_log import LogEntry, format_redis_cli
from kelid.services.command_log import CommandLog

REFRESH_MS = 150
NOTE_OK = "Read-only: Kelid has sent no write commands."


class CommandLogView(Protocol):
    def set_visible(self, visible: bool) -> None: ...
    def set_title(self, text: str) -> None: ...
    def set_rows(self, rows: list[tuple]) -> None: ...   # (seq, time, command, duration, result, tip, status)
    def set_summary(self, count: str, note: str, warn: bool, empty: str, clear_filter: bool) -> None: ...
    def set_toggle_text(self, text: str) -> None: ...
    def set_paused(self, paused: bool) -> None: ...
    def set_clipboard(self, text: str) -> None: ...
    def show_status(self, text: str) -> None: ...
    def focus_table(self) -> None: ...


class Scheduler(Protocol):
    def post_delayed(self, ms: int, fn: Callable[[], None]) -> None: ...


def _duration(ms: float | None) -> str:
    if ms is None:
        return "…"
    return f"{ms:.1f} ms" if ms < 10 else f"{ms:,.0f} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


class CommandLogPresenter:
    def __init__(self, view: CommandLogView, log: CommandLog, scheduler: Scheduler, server_name: str = ""):
        self._view = view
        self._log = log
        self._sched = scheduler
        self._name = server_name
        self._filter = ""
        self._paused = False
        self._frozen_at = 0           # sequence number shown when Pause was pressed
        self._scheduled = False
        self._open = False
        self._closed = False
        self._clear_base = 0          # commands counted before the last Clear (the note counts since then)
        log.subscribe(self._on_changed)

    # ---- worker thread -> UI --------------------------------------------------------
    def _on_changed(self) -> None:
        if self._scheduled or self._closed:
            return
        self._scheduled = True
        self._sched.post_delayed(REFRESH_MS, self._tick)

    def _tick(self) -> None:
        self._scheduled = False
        if self._closed:          # the panel may already be deleted
            return
        self._log.acknowledge()
        self._refresh()

    # ---- events from the view -----------------------------------------------------------
    def on_opened(self) -> None:
        self._view.set_title(f"Command log: {self._name}" if self._name else "Command log")
        self._view.set_visible(False)
        self._refresh()

    def on_toggle(self) -> None:
        self._open = not self._open
        self._view.set_visible(self._open)
        if self._open:
            self._refresh()
            self._view.focus_table()

    def on_close(self) -> None:
        if self._open:
            self._open = False
            self._view.set_visible(False)
            self._refresh()

    def on_filter_changed(self, text: str) -> None:
        self._filter = text
        self._refresh()

    def on_pause_toggled(self, paused: bool) -> None:
        self._paused = paused
        self._frozen_at = self._log.seq if paused else 0
        self._view.set_paused(paused)
        self._view.show_status("Paused" if paused else "Resumed")
        self._refresh()

    def on_clear(self) -> None:
        self._clear_base += len(self._log.snapshot())
        self._log.clear()
        self._frozen_at = self._log.seq if self._paused else 0
        self._refresh()

    def on_copy(self, seqs: list[int], fmt: str = "cli") -> None:
        wanted = set(seqs)
        rows = [e for e in self._log.snapshot() if e.seq in wanted]
        if not rows:
            return
        if fmt == "details":
            text = "\n".join("\t".join((_clock(e.ts), format_redis_cli(e), _duration(e.duration_ms), _result(e)))
                             for e in rows)
        else:
            text = "\n".join(format_redis_cli(e) for e in rows)
        self._view.set_clipboard(text)
        self._view.show_status(f"Copied {len(rows)} command{'s' if len(rows) != 1 else ''}")

    def on_clear_filter(self) -> None:
        self.on_filter_changed("")

    def close(self) -> None:
        self._closed = True

    # ---- rendering --------------------------------------------------------------------------
    def _matches(self, line: str) -> bool:
        f = self._filter.strip()
        if not f:
            return True
        neg = f.startswith("!")
        needle = f[1:].strip().lower() if neg else f.lower()
        return (needle not in line.lower()) if neg else (needle in line.lower())

    def _refresh(self) -> None:
        snap = self._log.snapshot()
        total = len([e for e in snap if e.status != "info"])
        shown_src = [e for e in snap if not self._paused or e.seq <= self._frozen_at]
        rows = []
        for e in shown_src:
            line = format_redis_cli(e)
            if not self._matches(line):
                continue
            rows.append((e.seq, _clock(e.ts), line, _duration(e.duration_ms), _result(e), e.error, e.status))
        new = len([e for e in snap if e.seq > self._frozen_at and e.status != "info"]) if self._paused else 0
        count = (f"Paused · {new} new" if self._paused else
                 f"{total:,} commands" + (f" · showing {len(rows):,}" if self._filter.strip() else ""))
        if self._log.dropped:
            count += f" · oldest {self._log.dropped:,} discarded (limit {self._log.capacity:,})"
        blocked = self._log.blocked_count
        note = (f"{blocked} write attempt{'s' if blocked != 1 else ''} blocked by the read-only gate (never sent)."
                if blocked else NOTE_OK)
        empty = ""
        if not rows:
            empty = (f"No commands match “{self._filter.strip()}”." if self._filter.strip()
                     else "No commands sent yet. Open a key or scan to see what Kelid sends to this server.")
        self._view.set_rows(rows)
        self._view.set_summary(count, note, blocked > 0, empty, bool(self._filter.strip()))
        self._view.set_toggle_text("Command log" if self._open else f"Command log · {total:,}")


def _clock(ts: float) -> str:
    t = time.localtime(ts)
    return time.strftime("%H:%M:%S", t) + f".{int((ts % 1) * 1000):03d}"


def _result(e: LogEntry) -> str:
    return {"ok": "OK", "error": "Error", "blocked": "Blocked", "pending": "…", "info": ""}[e.status]
