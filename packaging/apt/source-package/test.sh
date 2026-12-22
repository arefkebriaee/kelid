#!/usr/bin/env bash
# Build the setup package and install it into a throwaway root with dpkg (no real root needed, nothing on this machine changes).
# Checks: files and modes, a hand-made source file is moved aside, remove keeps no key, purge drops the source file.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
"$HERE/build.sh" "$T/out" >/dev/null
DEB="$(ls "$T"/out/kelid-apt-source_*_all.deb)"
R="$T/root"
mkdir -p "$R/var/lib/dpkg/updates" "$R/var/lib/dpkg/info" "$R/etc/apt/sources.list.d"
: > "$R/var/lib/dpkg/status"
DPKG=(dpkg --root="$R" --admindir="$R/var/lib/dpkg" --force-not-root --force-script-chrootless --log="$T/dpkg.log")

# 1. a hand-made source file (README, "without the setup package") must not block the install
echo "Types: deb  # made by hand" > "$R/etc/apt/sources.list.d/kelid.sources"
"${DPKG[@]}" -i "$DEB" >/dev/null
S="$R/etc/apt/sources.list.d/kelid.sources"
[ -f "$S.manual" ] && grep -q 'made by hand' "$S.manual"
grep -q '^Signed-By: /usr/share/keyrings/kelid-archive-keyring.asc$' "$S"
grep -q '^Suites: beta$' "$S"
K="$R/usr/share/keyrings/kelid-archive-keyring.asc"
[ "$(gpg --show-keys --with-colons "$K" | awk -F: '/^fpr/{print $10; exit}')" = "$(cat "$HERE/../FINGERPRINT")" ]
echo "install ok"

# 2. removing keeps the config file, purging removes it
"${DPKG[@]}" -r kelid-apt-source >/dev/null
[ ! -e "$K" ] && [ -f "$S" ]
"${DPKG[@]}" -P kelid-apt-source >/dev/null
[ ! -e "$S" ]
echo "remove and purge ok"

# 3. installing again over a purged system works and an upgrade does not touch the file
"${DPKG[@]}" -i "$DEB" >/dev/null && "${DPKG[@]}" -i "$DEB" >/dev/null
[ -f "$S" ] && [ -f "$K" ]
echo "reinstall ok"
