#!/usr/bin/env bash
# Build a signed apt repository tree (amd64) from .deb files. Nothing is uploaded; the result is a folder to publish.
#
# Usage: build-repo.sh OUTDIR KEYID SUITE=DEB [SUITE=DEB ...]
#   OUTDIR  the site folder to create (it is emptied first)
#   KEYID   the GPG signing key (a fingerprint); the key must be in the current GNUPGHOME. If the key has a passphrase,
#           put it in the APT_SIGNING_PASSPHRASE environment variable.
#   SUITE=DEB  (the kelid app .deb or the kelid-apt-source setup .deb) put this .deb into that suite, e.g. beta=dist/kelid_0.9.1-1_amd64.deb stable=dist/kelid_1.0-1_amd64.deb
#              (a .deb can be listed under several suites; the pool holds one copy)
# Env: VALID_DAYS (default 30): the Release file expires after this many days, so a frozen mirror stops being trusted.
#      PUBKEY_ASC: path of the ASCII-armored public key to publish next to the repo (default: exported from GNUPGHOME).
set -euo pipefail

[ $# -ge 3 ] || { sed -n '2,11p' "$0"; exit 2; }
OUT="$1"; KEYID="$2"; shift 2
VALID_DAYS="${VALID_DAYS:-30}"
ARCH=amd64
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -z "${PUBKEY_ASC:-}" ] || PUBKEY_ASC="$(readlink -f "$PUBKEY_ASC")"   # the script changes directory below

gpg_sign() {   # non-interactive; the passphrase comes from the environment when set
  if [ -n "${APT_SIGNING_PASSPHRASE:-}" ]; then
    printf '%s' "$APT_SIGNING_PASSPHRASE" | gpg --batch --yes --pinentry-mode loopback --passphrase-fd 0 -u "$KEYID" "$@"
  else
    gpg --batch --yes --pinentry-mode loopback -u "$KEYID" "$@"
  fi
}

rm -rf "$OUT"; mkdir -p "$OUT/pool/main/k/kelid"
declare -A SUITE_DEBS=()
for pair in "$@"; do
  suite="${pair%%=*}"; deb="${pair#*=}"
  [ -f "$deb" ] || { echo "not a file: $deb" >&2; exit 1; }
  case "$suite" in *[!a-z0-9]*|"") echo "bad suite name: $suite" >&2; exit 1;; esac
  # the repository carries the app (amd64) and the setup package (all); nothing else
  case "$(dpkg-deb -f "$deb" Package):$(dpkg-deb -f "$deb" Architecture)" in
    kelid:"$ARCH"|kelid-apt-source:all) ;;
    *) echo "$deb is not a Kelid package for this repository" >&2; exit 1;;
  esac
  [ -e "$OUT/pool/main/k/kelid/$(basename "$deb")" ] || cp "$deb" "$OUT/pool/main/k/kelid/"
  SUITE_DEBS[$suite]+="pool/main/k/kelid/$(basename "$deb")"$'\n'
done

NOW="$(date -Ru | sed 's/+0000/UTC/')"
UNTIL="$(date -Ru -d "+${VALID_DAYS} days" | sed 's/+0000/UTC/')"
cd "$OUT"
for suite in "${!SUITE_DEBS[@]}"; do
  bin="dists/$suite/main/binary-$ARCH"; mkdir -p "$bin"
  # apt-ftparchive indexes a folder, so give it one holding links to only this suite's packages (Filename stays pool/...)
  stage="$(mktemp -d)"; mkdir -p "$stage/pool/main/k/kelid"
  while IFS= read -r f; do [ -n "$f" ] && ln -s "$PWD/$f" "$stage/$f"; done <<< "$(printf '%s' "${SUITE_DEBS[$suite]}" | sort -u)"
  apt-ftparchive packages "$stage/pool" 2>/dev/null | sed "s#^Filename: $stage/#Filename: #" > "$bin/Packages"
  rm -rf "$stage"
  [ -s "$bin/Packages" ] || { echo "no packages indexed for $suite" >&2; exit 1; }
  gzip -9nk "$bin/Packages"
  printf 'Archive: %s\nComponent: main\nArchitecture: %s\nOrigin: Kelid\nLabel: Kelid\n' "$suite" "$ARCH" > "$bin/Release"
  apt-ftparchive \
    -o APT::FTPArchive::Release::Origin=Kelid -o APT::FTPArchive::Release::Label=Kelid \
    -o APT::FTPArchive::Release::Suite="$suite" -o APT::FTPArchive::Release::Codename="$suite" \
    -o APT::FTPArchive::Release::Architectures="$ARCH" -o APT::FTPArchive::Release::Components=main \
    -o APT::FTPArchive::Release::Date="$NOW" -o APT::FTPArchive::MD5=false -o APT::FTPArchive::SHA1=false \
    -o APT::FTPArchive::Release::Description="Kelid, a desktop client for Redis and Valkey ($suite)" \
    release "dists/$suite" > "dists/$suite/Release.tmp"
  # apt-ftparchive has no working Valid-Until option: add the line after Date (apt refuses an expired Release)
  awk -v u="$UNTIL" '{print} /^Date:/{print "Valid-Until: " u}' "dists/$suite/Release.tmp" > "dists/$suite/Release"
  rm "dists/$suite/Release.tmp"
  gpg_sign --clearsign -o "dists/$suite/InRelease" "dists/$suite/Release"
  gpg_sign --armor --detach-sign -o "dists/$suite/Release.gpg" "dists/$suite/Release"
done

if [ -n "${PUBKEY_ASC:-}" ]; then cp "$PUBKEY_ASC" kelid.asc; else gpg --armor --export "$KEYID" > kelid.asc; fi
[ -s kelid.asc ] || { echo "no public key to publish" >&2; exit 1; }
cp "$HERE/index.html" index.html
echo "built $OUT: suites: ${!SUITE_DEBS[*]}"
