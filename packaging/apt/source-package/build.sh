#!/usr/bin/env bash
# Build kelid-apt-source_<version>_all.deb: the setup package that adds the Kelid apt repository to a machine.
# It installs the public signing key and the repository source file, so a user needs one download and then
# "sudo apt install kelid". Nothing here is secret and the package is not signed (apt checks the repository itself).
#
# Usage: build.sh OUTDIR
# Env:   DEB_MAINTAINER (default: Kelid maintainers <noreply@users.noreply.github.com>)
# Bump VERSION when the key or the repository address changes; the repository then ships the new package as an upgrade.
set -euo pipefail

OUT="${1:?usage: build.sh OUTDIR}"
HERE="$(cd "$(dirname "$0")" && pwd)"
APT_DIR="$(cd "$HERE/.." && pwd)"
VERSION="$(tr -d '[:space:]' < "$HERE/VERSION")"
MAINT="${DEB_MAINTAINER:-Kelid maintainers <noreply@users.noreply.github.com>}"
KEY="$APT_DIR/kelid-apt-public.asc"
[ -s "$KEY" ] || { echo "missing $KEY" >&2; exit 1; }
[[ "$VERSION" =~ ^[0-9]+(\.[0-9]+)*$ ]] || { echo "bad version: $VERSION" >&2; exit 1; }

mkdir -p "$OUT"
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
chmod 0755 "$ROOT"
install -d -m 0755 "$ROOT/DEBIAN" "$ROOT/usr/share/keyrings" "$ROOT/etc/apt/sources.list.d"
install -m 0644 "$KEY" "$ROOT/usr/share/keyrings/kelid-archive-keyring.asc"
install -m 0644 "$HERE/kelid.sources" "$ROOT/etc/apt/sources.list.d/kelid.sources"
find "$ROOT" -type d -exec chmod 0755 {} +
echo /etc/apt/sources.list.d/kelid.sources > "$ROOT/DEBIAN/conffiles"
install -m 0755 "$HERE/preinst" "$ROOT/DEBIAN/preinst"
SIZE="$(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)"
cat > "$ROOT/DEBIAN/control" <<CONTROL
Package: kelid-apt-source
Version: $VERSION
Architecture: all
Maintainer: $MAINT
Installed-Size: $SIZE
Section: misc
Priority: optional
Homepage: https://github.com/arefkebriaee/kelid
Description: Kelid apt repository (signing key and source file)
 Adds the signed Kelid package repository to apt, so that "apt install kelid"
 and "apt upgrade" work. The key is trusted for this repository only.
CONTROL
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$OUT/kelid-apt-source_${VERSION}_all.deb" >/dev/null
echo "built $OUT/kelid-apt-source_${VERSION}_all.deb"
