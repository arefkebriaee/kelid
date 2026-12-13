# Kelid

> A desktop client for Redis and Valkey that shows you what is really stored, and never changes it.

**Status: pre-alpha, read-only.** Kelid is under active development and has no release yet. This version cannot write to your server: there is no editing, no delete and no console. Expect missing features and rough edges.

Kelid is an independent project. It is not affiliated with Redis Ltd. or the Valkey project.

## What it does today

- Save many server profiles and open several at once. Passwords go to the operating system keyring, not to a file.
- Browse keys with `SCAN` (never `KEYS`) as a tree or a flat list, with filter, type filters, sorting and all databases.
- View string, hash, list, set and sorted-set values as Raw, Text, Hex or JSON. Large values load in chunks and collections load in pages of 500 rows.
- The JSON view keeps number formatting (`12345678901234567890` and `1.10` are shown as stored), key order and duplicate keys, and reports errors with a line and column.
- Persian and other right-to-left text is displayed in the correct visual order. The interface itself is English only.
- Reconnects automatically with backoff when the server goes away.
- Shows a command log of every command Kelid sends. Press F1 in the app for the user guide.

## Safety: read-only by design

Every command passes through one gate that allows a fixed list of read commands and refuses everything else. Kelid does not write to your server, in this version, under any setting.

## Run from source

Prerequisites: Linux (Ubuntu is the first supported platform), Python 3.10 or newer, and a Redis or Valkey server you can reach.

```bash
git clone <this repository>
cd kelid
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
python -m kelid
```

`pip install -e .` installs the dependencies from `pyproject.toml` (PySide6, redis-py with hiredis, keyring). Kelid never writes passwords to its profile file; if no keyring backend is available, saving a password reports an error.

## Not done yet

Continuous integration, an AppImage package, tests against real Redis and Valkey servers, SSH tunnels, editing and other platforms. See [CONTRIBUTING.md](CONTRIBUTING.md) if you want to help.

## License

[MIT](LICENSE)
