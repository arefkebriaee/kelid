"""Logic of a server's console window (FR-CLI-001 to -003, -007, -010, -012, SAFE-007, SAFE-010). No PySide.

One line in, one command out: parse like redis-cli, guard dangerous commands by environment, warn before a whole
collection is read, send on the console's own connection, show the reply as the server gave it."""
from __future__ import annotations

from typing import Callable, Protocol

from kelid.domain.cli_parser import ParseError, join_args, split_args
from kelid.domain.command_log import mask_args
from kelid.domain.console_render import render
from kelid.domain.profile import ConnectionProfile
from kelid.domain.safety import DEFAULT_DANGEROUS, UNBOUNDED_LIMIT, dangerous_match, guard_level, unbounded_probe, unsupported_reason
from kelid.services.console_session import ConsoleResult
from kelid.ui.confirm_dialog_presenter import ConfirmHost, ConfirmSpec

HELP = ("Type a command as in redis-cli, for example  SET greeting \"hello world\"  or  HGETALL user:1.\n"
        "Quotes and escapes work like redis-cli (\"\\x41\\n\", 'single'). Up and Down walk the history; Ctrl+R searches it.\n"
        "This console has its own connection: SELECT, MULTI and WATCH here do not change the key browser.\n"
        "clear empties this window; help shows this text.")


class ConsoleView(Protocol):
    def set_identity(self, title: str, env: str, color: str) -> None: ...
    def set_prompt(self, text: str) -> None: ...
    def append(self, text: str, kind: str) -> None: ...          # kind: cmd | reply | error | info | warn
    def clear_output(self) -> None: ...
    def set_input(self, text: str) -> None: ...
    def set_busy(self, busy: bool) -> None: ...
    def set_status(self, text: str) -> None: ...
    def show_history(self, items: list[str]) -> None: ...        # the search results
    def set_history_visible(self, visible: bool) -> None: ...
    def close_window(self) -> None: ...


Watch = Callable[[object, Callable[[object], None]], None]


class ConsolePresenter:
    def __init__(self, view: ConsoleView, console, watch: Watch, profile: ConnectionProfile, history, confirm: ConfirmHost,
                 dangerous=DEFAULT_DANGEROUS, limit: int = UNBOUNDED_LIMIT,
                 on_close: Callable[[], None] | None = None):
        self._view, self._console, self._watch, self._profile = view, console, watch, profile
        self._history, self._confirm, self._dangerous, self._limit = history, confirm, dangerous, limit
        self._busy = False
        self._raw = False
        self._nav: int | None = None        # position while walking the history with Up / Down
        self._draft = ""
        self._closed = False
        self._on_close = on_close

    def _prompt(self) -> str:
        p = self._profile
        return f"{p.host}:{p.port}[{self._console.db}]> "

    # ---- events from the view -----------------------------------------------------------------------
    def on_opened(self) -> None:
        p = self._profile
        self._view.set_identity(f"Console · {p.name}", p.env, p.effective_color())
        self._view.set_prompt(self._prompt())
        self._view.append(HELP, "info")
        self._view.set_busy(False)

    def on_raw_changed(self, raw: bool) -> None:
        self._raw = raw

    def on_submit(self, line: str) -> None:
        if self._busy or self._closed:
            return
        self._nav = None
        text = line.strip()
        if not text:
            return
        self._view.set_input("")
        if text.lower() == "clear":
            self._view.clear_output()
            return
        if text.lower() == "help":
            self._view.append(HELP, "info")
            return
        try:
            args = split_args(line.encode("utf-8", "surrogateescape"))
        except ParseError as exc:
            self._view.append(self._prompt() + text, "cmd")
            self._view.append(f"(error) {exc}", "error")
            return
        if not args:
            return
        shown = join_args(mask_args(args))
        self._history.add(shown)
        self._view.append(self._prompt() + shown, "cmd")
        why = unsupported_reason(args)
        if why:
            self._view.append(why, "warn")
            return
        matched = dangerous_match(args, self._dangerous)
        level = guard_level(self._profile.env, matched)
        if level:
            p = self._profile
            spec = ConfirmSpec("Dangerous command",
                               f"{matched} is on the dangerous-command list. It is about to run on {p.name} ({p.env}). "
                               "Check the command, then confirm.", (shown,), p.name if level == "typed" else None,
                               "Send command", True, decision=True)
            self._confirm(spec, lambda: self._precheck(args))
        else:
            self._precheck(args)

    def _precheck(self, args: list[bytes]) -> None:
        probe = unbounded_probe(args)
        if probe is None:
            self._send(args)
            return
        self._set_busy(True)
        self._watch(self._console.size_of(probe), lambda n: self._sized(n, args))

    def _sized(self, n: object, args: list[bytes]) -> None:
        self._set_busy(False)
        if isinstance(n, int) and n > self._limit:
            name = args[0].decode("ascii", "replace").upper()
            spec = ConfirmSpec("Large read",
                               f"{name} reads all {n:,} items of {join_args([args[1]])} in one reply, and there is no limit. "
                               f"Anything above {self._limit:,} items can stall the server and this window. Send it anyway?",
                               (join_args(mask_args(args)),), None, "Send anyway", False, decision=True)
            self._confirm(spec, lambda: self._send(args))
            return
        self._send(args)

    def _send(self, args: list[bytes]) -> None:
        self._set_busy(True)
        self._watch(self._console.run(args), lambda r: self._done(r, args))

    def _done(self, r: object, args: list[bytes]) -> None:
        self._set_busy(False)
        if self._closed:
            return
        if isinstance(r, BaseException):
            self._view.append(f"(error) {r}", "error")
        elif isinstance(r, ConsoleResult):
            if r.notice:
                self._view.append(r.notice, "warn")
            if r.kind == "reply":
                out = render(r.reply, self._raw)
                self._view.append(out.text, "reply")
                if out.truncated:
                    self._view.append(f"Shown part of the reply ({out.size:,} bytes of data in all).", "warn")
            elif r.kind == "error":
                self._view.append(f"(error) {r.text}", "error")
            else:
                self._view.append(r.text, "error")
            self._view.set_status(f"{r.ms:.1f} ms" if r.kind in ("reply", "error") else "")
        self._view.set_prompt(self._prompt())

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._view.set_busy(busy)

    # ---- history -------------------------------------------------------------------------------------
    def on_history_step(self, up: bool, current: str) -> None:
        items = self._history.items()
        if not items:
            return
        if self._nav is None:
            self._draft, self._nav = current, len(items)
        self._nav = max(0, self._nav - 1) if up else min(len(items), self._nav + 1)
        self._view.set_input(self._draft if self._nav >= len(items) else items[self._nav])

    def on_history_search(self, query: str) -> None:
        self._view.show_history(self._history.search(query))

    def on_history_toggle(self, visible: bool) -> None:
        self._view.set_history_visible(visible)
        if visible:
            self._view.show_history(self._history.search(""))

    def on_history_pick(self, line: str) -> None:
        self._view.set_input(line)
        self._view.set_history_visible(False)

    def on_closed(self) -> None:
        self._closed = True
        self._console.close()
        if self._on_close is not None:
            self._on_close()
