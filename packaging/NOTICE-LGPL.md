# Third-party notices

Kelid itself is MIT licensed (see LICENSE).

This package bundles Qt 6 and PySide6 (Qt for Python), which are licensed under the
GNU Lesser General Public License v3 (LGPL-3.0). Kelid links to them dynamically and ships them as
separate shared libraries (`.so` files) inside the application folder, so you can replace them with
your own build of a compatible Qt or PySide6 version.

- Qt: https://www.qt.io/  (source: https://download.qt.io/official_releases/qt/)
- PySide6: https://pypi.org/project/PySide6/  (source: https://code.qt.io/cgit/pyside/pyside-setup.git/)

The license text of every bundled Python package is in the `licenses/` folder next to this file.
