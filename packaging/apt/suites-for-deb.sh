#!/usr/bin/env bash
# Print which apt suites a .deb belongs in: "stable beta" for a final release of 1.0 or later, otherwise "beta".
# Usage: suites-for-deb.sh path/to/kelid_<version>_amd64.deb
set -euo pipefail
v="$(dpkg-deb -f "$1" Version)"
if [[ "$v" =~ ^([1-9][0-9]*)\.[0-9.]+(-[0-9]+)?$ ]]; then echo "stable beta"; else echo "beta"; fi
