#!/usr/bin/env bash
# Build the apt repo from a .deb with a THROWAWAY key and check it with the real apt (no root, nothing installed).
# Usage: packaging/apt/test-local.sh path/to/kelid_<version>_amd64.deb
set -euo pipefail
DEB="$(readlink -f "$1")"
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export GNUPGHOME="$T/gnupg"; mkdir -m 700 "$GNUPGHOME"
gpg --batch --quiet --passphrase '' --quick-generate-key "Kelid test repo <test@example.invalid>" ed25519 sign 1d
KEYID="$(gpg --batch --list-keys --with-colons | awk -F: '/^fpr/{print $10; exit}')"

"$HERE/source-package/build.sh" "$T/src" >/dev/null
SRC="$(ls "$T"/src/kelid-apt-source_*_all.deb)"
"$HERE/build-repo.sh" "$T/site" "$KEYID" "beta=$DEB" "stable=$DEB" "beta=$SRC" "stable=$SRC"
V1="$(gpg --verify "$T/site/dists/beta/InRelease" 2>&1)"; [[ "$V1" == *"Good signature"* ]]
V2="$(gpg --verify "$T/site/dists/stable/Release.gpg" "$T/site/dists/stable/Release" 2>&1)"; [[ "$V2" == *"Good signature"* ]]
grep -q '^Valid-Until:' "$T/site/dists/stable/Release"

# apt as a normal user, with its state in a temp dir
mkdir -p "$T/apt/state/lists/partial" "$T/apt/cache/archives/partial" "$T/apt/etc/sources.list.d" "$T/apt/etc/keyrings"
cp "$T/site/kelid.asc" "$T/apt/etc/keyrings/kelid.asc"
cat > "$T/apt/etc/sources.list.d/kelid.sources" <<SRC
Types: deb
URIs: file://$T/site
Suites: stable
Components: main
Architectures: amd64
Signed-By: $T/apt/etc/keyrings/kelid.asc
SRC
APT=(-o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts="$T/apt/etc/sources.list.d" -o Dir::State="$T/apt/state"
     -o Dir::Cache="$T/apt/cache" -o Dir::State::status=/var/lib/dpkg/status -o Debug::NoLocking=1 -o APT::Architecture=amd64
     -o Dir::Etc::trusted=/dev/null -o Dir::Etc::trustedparts=/dev/null)
apt-get "${APT[@]}" update
apt-cache "${APT[@]}" policy kelid | tee "$T/policy"
POL="$(cat "$T/policy")"; [[ "$POL" == *"Candidate: "* && "$POL" != *"Candidate: (none)"* ]]
# the setup package is in the repository too, with its Architecture: all
POL2="$(apt-cache "${APT[@]}" policy kelid-apt-source)"; [[ "$POL2" == *"Candidate: 1.0"* ]]

# a tampered repo must be refused
sed -i 's/^Version: .*/Version: 9.9/' "$T/site/dists/stable/main/binary-amd64/Packages"
rm -rf "$T/apt/state/lists"; mkdir -p "$T/apt/state/lists/partial"
OUT2="$(apt-get "${APT[@]}" update 2>&1 || true)"
if [[ "$OUT2" =~ (Hash\ Sum\ mismatch|Some\ index\ files\ failed|unexpected\ size|Failed\ to\ fetch) ]]; then
  echo "tampered repo was refused: ok"
else echo "tampered repo was NOT refused" >&2; exit 1; fi
echo "apt repo test: ok"
