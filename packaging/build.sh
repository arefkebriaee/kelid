#!/usr/bin/env bash
# Build the Linux packages: a PyInstaller onedir bundle, an AppImage and a .deb.
# Usage: packaging/build.sh            (run from anywhere)
# Needs: a venv with the app's dependencies and pyinstaller (BUILD_VENV), appimagetool (APPIMAGETOOL), dpkg-deb.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD_VENV="${BUILD_VENV:-$ROOT/../build/venv}"
APPIMAGETOOL="${APPIMAGETOOL:-$ROOT/../build/tools/appimagetool-x86_64.AppImage}"
OUT="${OUT:-$ROOT/dist}"
VERSION="$(sed -n 's/^version *= *"\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -1)"
ARCH="$(dpkg --print-architecture 2>/dev/null || echo amd64)"
WORK="$ROOT/build/pkg"

rm -rf "$WORK" "$OUT"; mkdir -p "$WORK" "$OUT"

echo "== PyInstaller (onedir) =="
(cd "$ROOT" && "$BUILD_VENV/bin/pyinstaller" --noconfirm --clean --distpath "$WORK/dist" --workpath "$WORK/work" packaging/kelid.spec >"$WORK/pyinstaller.log" 2>&1) \
  || { tail -30 "$WORK/pyinstaller.log"; exit 1; }
BUNDLE="$WORK/dist/kelid"

echo "== notices =="
mkdir -p "$BUNDLE/licenses"
cp "$ROOT/LICENSE" "$BUNDLE/licenses/KELID-MIT.txt"
cp "$ROOT/packaging/NOTICE-LGPL.md" "$BUNDLE/NOTICE-LGPL.md"
# licenses of the Python packages that PyInstaller actually bundled (it copies their .dist-info)
for b in "$BUNDLE"/_internal/*.dist-info; do
  n="$(basename "$b" .dist-info)"
  d="$(ls -d "$BUILD_VENV"/lib/python*/site-packages/"$n".dist-info)"
  for f in "$d"/licenses/* "$d"/LICENSE* "$d"/COPYING*; do
    [ -f "$f" ] && cp "$f" "$BUNDLE/licenses/${n}-$(basename "$f")" || true
  done
done
# Qt and PySide6 (LGPL-3.0): the wheels carry no license text, so use the system copy
cp /usr/share/common-licenses/LGPL-3 "$BUNDLE/licenses/Qt-PySide6-LGPL-3.0.txt"
cp /usr/share/common-licenses/GPL-3 "$BUNDLE/licenses/GPL-3.0.txt"
mkdir -p "$BUNDLE/sbom"
cp "$BUILD_VENV"/lib/python*/site-packages/pyside6_essentials-*.dist-info/sboms/* "$BUNDLE/sbom/" 2>/dev/null || true
chmod -R u=rwX,go=rX "$BUNDLE"

echo "== AppImage =="
APPDIR="$WORK/Kelid.AppDir"
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/share/icons/hicolor/scalable/apps"
cp -a "$BUNDLE" "$APPDIR/usr/lib/kelid"
cp "$ROOT/packaging/kelid.desktop" "$APPDIR/kelid.desktop"
cp "$ROOT/src/kelid/ui/assets/kelid.svg" "$APPDIR/kelid.svg"
cp "$ROOT/src/kelid/ui/assets/kelid.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/kelid.svg"
cat > "$APPDIR/AppRun" <<'RUN'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/kelid/kelid" "$@"
RUN
chmod +x "$APPDIR/AppRun"
ARCH=x86_64 "$APPIMAGETOOL" --appimage-extract-and-run --no-appstream "$APPDIR" "$OUT/Kelid-$VERSION-x86_64.AppImage" >"$WORK/appimage.log" 2>&1 \
  || { tail -20 "$WORK/appimage.log"; exit 1; }

echo "== .deb =="
DEB="$WORK/deb"
mkdir -p "$DEB/DEBIAN" "$DEB/opt" "$DEB/usr/bin" "$DEB/usr/share/applications" \
         "$DEB/usr/share/icons/hicolor/scalable/apps" "$DEB/usr/share/doc/kelid"
cp -a "$BUNDLE" "$DEB/opt/kelid"
ln -s /opt/kelid/kelid "$DEB/usr/bin/kelid"
cp "$ROOT/packaging/kelid.desktop" "$DEB/usr/share/applications/kelid.desktop"
cp "$ROOT/src/kelid/ui/assets/kelid.svg" "$DEB/usr/share/icons/hicolor/scalable/apps/kelid.svg"
cp "$ROOT/LICENSE" "$DEB/usr/share/doc/kelid/copyright"
SIZE="$(du -sk "$DEB/opt" | cut -f1)"
cat > "$DEB/DEBIAN/control" <<CTL
Package: kelid
Version: $VERSION
Section: database
Priority: optional
Architecture: $ARCH
Maintainer: Kelid maintainers <noreply@users.noreply.github.com>
Installed-Size: $SIZE
Depends: libc6, libglib2.0-0t64 | libglib2.0-0, libfreetype6, libpng16-16t64 | libpng16-16, libxcb1, libxcb-shm0, libxcb-sync1, libxcb-xfixes0, libxcb-render0, libxcb-util1, libegl1, libgl1, libfontconfig1, libdbus-1-3, libxkbcommon0, libxkbcommon-x11-0, libxcb-cursor0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-shape0, libxcb-xinerama0, libxcb-xkb1
Recommends: gnome-keyring | kwalletmanager
Homepage: https://github.com/arefkebriaee/kelid
Description: Desktop client for Redis and Valkey
 Browse keys, view and edit values, run commands, on many servers at once.
CTL
find "$DEB" -type d -exec chmod 755 {} +
find "$DEB" -type f ! -perm /111 -exec chmod 644 {} +
fakeroot dpkg-deb --build --root-owner-group -Zxz "$DEB" "$OUT/kelid_${VERSION}_${ARCH}.deb" >/dev/null

( cd "$OUT" && sha256sum * > SHA256SUMS )
ls -l "$OUT"
