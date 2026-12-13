#!/bin/sh
# Reproduce everything for S3. CPU-light (about 5 s per platform). No window is shown, the real clipboard is never touched
# on xcb/wayland. python-bidi (reference UBA, dev-only) is vendored in .deps via:
#   ../.venv/bin/pip install --target .deps python-bidi==0.6.6
set -e
cd "$(dirname "$0")"
PY=../.venv/bin/python
$PY corpus_build.py
for p in offscreen xcb wayland; do
  echo "== $p"
  QT_QPA_PLATFORM=$p $PY -m pytest -q -p no:cacheprovider test_s3.py 2>&1 | tail -2
  QT_QPA_PLATFORM=$p $PY fonts_probe.py > /dev/null
  QT_QPA_PLATFORM=$p $PY layout_fingerprint.py
  QT_QPA_PLATFORM=$p $PY screenshots.py $([ $p = offscreen ] && echo --full)
done
$PY layout_fingerprint.py --compare
