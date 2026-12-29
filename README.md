# Kelid

> A desktop client for Redis and Valkey that shows you what is really stored, and changes only what you ask it to.

**Status: beta, published as pre-releases.** The editing features are complete. The 0.9.x builds are on the [Releases page](https://github.com/arefkebriaee/kelid/releases) as pre-releases while Kelid is tried for 30 days on real servers before a stable release. You can browse, create and edit keys of the five core types (string, hash, list, set, sorted set), rename, duplicate, set expiry, delete one key or many by pattern, and run any command in a console that asks before dangerous ones. Version 0.9.3 adds a stream viewer, a Pub/Sub viewer and SSH tunnels; adding, deleting and acknowledging stream entries and publishing messages are in the source and not yet in a release. The test suite passes against Redis 7.2, 7.4 and 8.0 and Valkey 8 and 9, including values of 100 MB and collections of a million members. Every server is writable, so point Kelid at data you can afford to lose. Not built yet: stream trimming on its own, consumer-group management and platforms other than Ubuntu. Expect rough edges.

Kelid is an independent project. It is not affiliated with Redis Ltd. or the Valkey project.

## What it does today

- Save many server profiles and open several at once, each with its own connection. Tag a server prod, stage, dev or local; the tag sets its colour and how careful Kelid is. Passwords go to the operating system keyring, not to a file.
- Browse keys with `SCAN` (never `KEYS`) as a tree or a flat list, with filter, type filters, sorting and all databases.
- View string, hash, list, set and sorted-set values as Raw, Text, Hex or JSON. Large values load in chunks and collections load in pages of 500 rows.
- The JSON view keeps number formatting (`12345678901234567890` and `1.10` are shown as stored), key order and duplicate keys, and reports errors with a line and column.
- Read streams: entries, consumer groups, pending entries and consumers. Looking never changes a group.
- Add a stream entry (with optional `MAXLEN` or `MINID` trimming), delete an entry and acknowledge pending entries. Acknowledging skips any entry that another consumer claimed in the meantime.
- Persian and other right-to-left text is displayed in the correct visual order. The interface itself is English only.
- Create and edit keys of the five core types. Edit a string, or add, change and remove hash fields and list, set and sorted-set members. Rename, duplicate, set or clear the expiry, and delete a key.
- Delete many keys at once by a glob pattern: Kelid lists the matches first and deletes only after you confirm.
- Run any command in a console that has its own connection and is separate from the browser. It formats replies like `redis-cli`, keeps a masked history per server and asks before dangerous commands.
- Watch Pub/Sub channels and patterns in a separate window: a message list with pause, clear and filters, and the payload as Raw, Text, JSON or Hex. It shows how many messages it had to drop and where the connection was lost. You can publish a message from the same window; on a prod server it is always confirmed first.
- Reconnects automatically with backoff when the server goes away.
- Reach a server through an SSH tunnel: log in with a key file and passphrase, the SSH agent or a password, through up to four jump servers. Kelid asks you to trust each SSH server's key the first time, refuses a changed key, keeps its own `known_hosts` file and never reads `~/.ssh`. Passphrases and passwords are kept only in the keyring. The console shares the tunnel.
- Shows a command log of every command Kelid sends, and keeps a local audit log of writes.
- Can tell you when a newer version exists, if you turn that on, and update an AppImage install in place (see [Update](#update)).
- Press F1 in the app for the user guide.

## Safety

- **One gate for the browser and the editors.** Everything they send passes a gate that allows a fixed list of read commands and a fixed set of typed write commands, and refuses everything else.
- **Edits are checked and never repeated.** A change is compare-and-set: if the key changed on the server since you opened it, Kelid shows the conflict instead of overwriting. A write is never sent twice; if the connection drops after a command went out, Kelid says the outcome is unknown rather than retrying.
- **You see the command first.** Each write shows its exact command before it is sent. That preview is a per-server setting you can turn off, but decisions such as overwriting an existing key, a conflict, or a rename onto an existing name are always shown.
- **Prod servers need more.** Destructive actions on a server tagged prod (deleting, renaming, overwriting, bulk delete) require typing the server's name.
- **The console is the one exception.** It can send any command, on its own connection. A list of dangerous commands asks for confirmation on stage servers and for the typed server name on prod servers; dev and local servers are not asked. Replies to large reads such as `HGETALL` ask first when the result is big. It never sends a command twice either.
- **Nothing sensitive is logged.** The audit log records the command name, the key, a digest of the new value and the result, never the value or a password. The console history masks `AUTH` and similar commands. Nothing is uploaded; Kelid has no telemetry.

Every server is writable, so tag your servers honestly and keep a backup of anything you cannot lose.

## Install

> Packages are attached to each GitHub release on the [Releases page](https://github.com/arefkebriaee/kelid/releases). The 0.9.x builds are pre-releases, so GitHub does not show them as "latest": open the release list. The packages are not signed yet; check the download against `SHA256SUMS` from the same release. You can also [run from source](#run-from-source).

Ubuntu (x86_64) is the first supported platform. Pick one package:

**AppImage** (no root needed)

```bash
sha256sum -c SHA256SUMS --ignore-missing
chmod +x Kelid-<version>-x86_64.AppImage
./Kelid-<version>-x86_64.AppImage
```

Keep the AppImage in a folder you own (for example `~/Applications`) and do not run it from a download or build folder that gets cleaned: the in-app update replaces this file. If it does not start, Ubuntu 22.04 and newer may lack FUSE 2: install it with `sudo apt install libfuse2t64` (`libfuse2` on 22.04), or run `./Kelid-<version>-x86_64.AppImage --appimage-extract-and-run`.

**.deb** (installs to `/opt/kelid`, adds `kelid` to your menu and `PATH`)

```bash
sha256sum -c SHA256SUMS --ignore-missing
sudo apt install ./kelid_<version>-1_amd64.deb
```

Remove it with `sudo apt remove kelid`. For saved passwords, Kelid needs a keyring such as `gnome-keyring` or KWallet; the `.deb` recommends one.

**apt repository** (signed; updates arrive with `sudo apt upgrade`)

Kelid is still in beta, so the repository only has the `beta` suite for now. The `stable` suite appears with version 1.0.

Install the setup package once. It adds the repository and its signing key; after that Kelid installs and updates like any other package:

```bash
curl -fsSLO https://arefkebriaee.github.io/kelid/apt/kelid-apt-source.deb
sudo apt install ./kelid-apt-source.deb
sudo apt install kelid
```

To see the key it installed: `gpg --show-keys --fingerprint /usr/share/keyrings/kelid-archive-keyring.asc`. The fingerprint must be `FD6A 2FE0 9669 203C 4886 118F CF20 5380 51DD 884F`.

**Without the setup package:** copy the whole block below into a terminal and run it once. It downloads the key, checks that its fingerprint is `FD6A 2FE0 9669 203C 4886 118F CF20 5380 51DD 884F`, and stops without changing anything if it differs. Only then does it add the repository and install Kelid.

```bash
(
set -e
KEY=$(mktemp)
curl -fsSL https://arefkebriaee.github.io/kelid/apt/kelid.asc -o "$KEY"
FPR=$(gpg --show-keys --with-colons "$KEY" | awk -F: '/^fpr/{print $10; exit}')
if [ "$FPR" != "FD6A2FE09669203C4886118FCF20538051DD884F" ]; then
  echo "Key fingerprint does not match ($FPR). Nothing was installed." >&2
  exit 1
fi
sudo install -d -m 0755 /etc/apt/keyrings
sudo install -m 0644 "$KEY" /etc/apt/keyrings/kelid.asc
rm -f "$KEY"
sudo tee /etc/apt/sources.list.d/kelid.sources >/dev/null <<'EOF'
Types: deb
URIs: https://arefkebriaee.github.io/kelid/apt
Suites: beta
Components: main
Architectures: amd64
Signed-By: /etc/apt/keyrings/kelid.asc
EOF
sudo apt update
sudo apt install kelid
)
```

After this one-time setup, `sudo apt install kelid` and `sudo apt upgrade` are all you need. The key is trusted for this repository only (`Signed-By`), not for the whole system.

Check that the install worked:

```bash
apt-cache policy kelid    # Installed and Candidate should show the same version, from arefkebriaee.github.io
kelid --version
```

To test the repository without installing anything (no root needed), download the package into a throwaway folder with your own apt state:

```bash
mkdir -p /tmp/kelid-apt/state/lists/partial /tmp/kelid-apt/cache/archives/partial /tmp/kelid-apt/sources.d /tmp/kelid-apt/dl
cp /etc/apt/sources.list.d/kelid.sources /tmp/kelid-apt/sources.d/
APT="-o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=/tmp/kelid-apt/sources.d -o Dir::State=/tmp/kelid-apt/state -o Dir::Cache=/tmp/kelid-apt/cache -o Debug::NoLocking=1"
apt-get $APT update && apt-cache $APT policy kelid
(cd /tmp/kelid-apt/dl && apt-get $APT download kelid)
```

A signature error on `update` means the key or repository is wrong: do not install.

The release workflow also installs each new `.deb` on Ubuntu 22.04 and 24.04 and starts it headless before anything is published.

Your servers and settings live in `~/.config/kelid` (or `$XDG_CONFIG_HOME/kelid`), not in the install folder, so installing, updating or removing the app does not touch them.

## Update

Kelid can tell you when a newer version exists. This is **off by default**: until you turn it on (or press the button yourself), Kelid sends no network request of its own, apart from the servers you configure.

- Open **Help › Check for updates…**. Tick **Check for updates automatically** to check at most once a day, or press **Check now** for a single check. Choose the **stable** or **beta** channel there.
- A check downloads one small signed file from github.com. It sends no install ID, no system details, no version number and no server information (GitHub can see your IP address, as with any web request). Kelid verifies the file against a key built into the app and ignores it if the signature, channel, expiry or order is wrong.
- If a newer version exists, a banner shows its number with **Release notes**, **Skip this version** and **Dismiss**. **Kelid never downloads or installs anything until you click.**

**AppImage: update in place.** If you run Kelid from an AppImage in a folder you can write to, the banner also has **Update now**. Kelid then:

1. downloads the new AppImage from GitHub (the file is about 65 MB) with a progress bar and a Cancel button, and checks its size and SHA-256 against the signed update information (a mismatch deletes the download);
2. starts the new file once to confirm it runs and reports the expected version;
3. replaces the old file in the same place and under the same name, so shortcuts keep working, and keeps the old version next to it as `<name>.prev`;
4. asks before restarting. **Restart now** closes the app, including open server connections.

The new file keeps the old file's name, so a file called `Kelid.AppImage` stays that name. If the new version fails to stay running for three starts in a row, Kelid puts the `.prev` file back and tells you. If a new version cannot start at all, run the `.prev` file, or rename it over the broken one. If the update cannot be applied (read-only folder, not enough disk space, a failed check), nothing is changed and the banner says why.

**Everything else (`.deb`, source, read-only location): update by hand.** Follow **Release notes** to the release page, download the package you installed with and install it the same way as above:

- **AppImage:** replace the old file with the new one and run `chmod +x` on it.
- **.deb:** run `sudo apt install ./kelid_<new-version>-1_amd64.deb`. This upgrades in place. Kelid never installs a `.deb` itself, because that needs root. If you installed from the apt repository (see Install), `sudo apt update && sudo apt upgrade` does this for you. On a `.deb` install the update banner has **Copy update command**, which puts the apt command for Kelid on the clipboard.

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

Package signing, in-app update installation and other platforms (macOS, Windows, Android, iOS). See [CONTRIBUTING.md](CONTRIBUTING.md) if you want to help.

## License

[MIT](LICENSE)
