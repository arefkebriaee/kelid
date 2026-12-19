# Kelid

> A desktop client for Redis and Valkey that shows you what is really stored, and changes only what you ask it to.

**Status: pre-release, no published release yet.** The editing features are complete and the first public build (v0.9 beta) waits for a 30-day trial on real servers. You can browse, create and edit keys of the five core types (string, hash, list, set, sorted set), rename, duplicate, set expiry, delete one key or many by pattern, and run any command in a console that asks before dangerous ones. The test suite passes against Redis 7.2, 7.4 and 8.0 and Valkey 8 and 9, including values of 100 MB and collections of a million members. Every server is writable, so point Kelid at data you can afford to lose. Not built yet: streams, Pub/Sub, SSH tunnels, mutual TLS and platforms other than Ubuntu. Expect rough edges.

Kelid is an independent project. It is not affiliated with Redis Ltd. or the Valkey project.

## What it does today

- Save many server profiles and open several at once. Passwords go to the operating system keyring, not to a file.
- Browse keys with `SCAN` (never `KEYS`) as a tree or a flat list, with filter, type filters, sorting and all databases.
- View string, hash, list, set and sorted-set values as Raw, Text, Hex or JSON. Large values load in chunks and collections load in pages of 500 rows.
- The JSON view keeps number formatting (`12345678901234567890` and `1.10` are shown as stored), key order and duplicate keys, and reports errors with a line and column.
- Persian and other right-to-left text is displayed in the correct visual order. The interface itself is English only.
- Reconnects automatically with backoff when the server goes away.
- Shows a command log of every command Kelid sends. Press F1 in the app for the user guide.

## Safety

Every command passes through one gate that allows a fixed list of read commands and a fixed set of typed write commands, and refuses everything else. Edits are compare-and-set, a write is never sent twice, and each write can show its exact command first (a per-server setting).

## Install

> Packages are attached to each GitHub release. No release has been published yet, so until one is, use [Run from source](#run-from-source). The packages are not signed yet; check the download against `SHA256SUMS` from the same release.

Ubuntu (x86_64) is the first supported platform. Pick one package:

**AppImage** (no root needed)

```bash
sha256sum -c SHA256SUMS --ignore-missing
chmod +x Kelid-<version>-x86_64.AppImage
./Kelid-<version>-x86_64.AppImage
```

If it does not start, Ubuntu 22.04 and newer may lack FUSE 2: install it with `sudo apt install libfuse2t64` (`libfuse2` on 22.04), or run `./Kelid-<version>-x86_64.AppImage --appimage-extract-and-run`.

**.deb** (installs to `/opt/kelid`, adds `kelid` to your menu and `PATH`)

```bash
sha256sum -c SHA256SUMS --ignore-missing
sudo apt install ./kelid_<version>_amd64.deb
```

Remove it with `sudo apt remove kelid`. For saved passwords, Kelid needs a keyring such as `gnome-keyring` or KWallet; the `.deb` recommends one.

Your servers and settings live in `~/.config/kelid` (or `$XDG_CONFIG_HOME/kelid`), not in the install folder, so installing, updating or removing the app does not touch them.

## Update

Kelid can tell you when a newer version exists. This is **off by default**: until you turn it on (or press the button yourself), Kelid sends no network request of its own, apart from the servers you configure.

- Open **Help › Check for updates…**. Tick **Check for updates automatically** to check at most once a day, or press **Check now** for a single check. Choose the **stable** or **beta** channel there.
- A check downloads one small signed file from github.com. It sends no install ID, no system details, no version number and no server information (GitHub can see your IP address, as with any web request). Kelid verifies the file against a key built into the app and ignores it if the signature, channel, expiry or order is wrong.
- If a newer version exists, a banner shows its number with **Release notes**, **Skip this version** and **Dismiss**. **Kelid never downloads or installs an update by itself.**

To update, follow **Release notes** to the release page, download the package you installed with and install it the same way as above:

- **AppImage:** replace the old file with the new one and run `chmod +x` on it.
- **.deb:** run `sudo apt install ./kelid_<new-version>_amd64.deb`. This upgrades in place.

In-app installation and rollback are planned for a later release (they are not part of this version).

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

Package signing, in-app update installation, SSH tunnels and other platforms (macOS, Windows, Android, iOS). See [CONTRIBUTING.md](CONTRIBUTING.md) if you want to help.

## License

[MIT](LICENSE)
