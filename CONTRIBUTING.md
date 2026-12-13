# Contributing to Kelid

Thanks for helping. Kelid is pre-alpha and read-only, so contributions are most useful when they keep it correct and safe. Please open an issue before starting anything large.

## Set up

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e . pytest pytest-qt
```

## Run the tests

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=src python -m pytest -q
```

All tests must pass before you open a pull request. Add tests with every change. The current tests use fakes and need no running server.

## Rules that every change must follow

### Read-only

Kelid never writes to a server in this version. Every command goes through `CommandGate` in `src/kelid/services/command_gate.py`, a fixed allow-list of read commands that refuses everything else. Do not add a write command, a console that sends arbitrary commands, or any bypass of the gate. Adding a new read command means adding it to the allow-list with a test. Never use `KEYS`; use `SCAN`.

### View and presenter

Every window and dialog has a view file and a presenter file (for example `browser_view.py` and `browser_presenter.py` in `src/kelid/ui/`).

- The view owns the widgets and has no logic.
- The presenter holds the logic, never touches a widget directly, and calls methods on its view.
- Pure logic with no Qt (decoders, paging, JSON formatting) lives in `src/kelid/domain/`.

### Data is shown as stored

Values are bytes. Decoders are views and never change what is shown as Raw or Hex. Do not repair, reformat or "fix" a value silently; show an inline error and keep the original visible.

### Keep secrets and private data out

Never commit passwords, tokens, hostnames, IP addresses or data from a real server. Use made-up values in tests, docs and screenshots.

### Language

The interface is English only. Persian and other right-to-left text must display correctly as value content, but the UI is not translated and does not mirror.

## Pull requests

Keep a pull request to one change. Describe what it does and how you tested it.
