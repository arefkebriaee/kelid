# Third-party notices

Kelid itself is MIT licensed (see LICENSE).

This package bundles Qt 6 and PySide6 (Qt for Python), which are licensed under the
GNU Lesser General Public License v3 (LGPL-3.0). Kelid links to them dynamically and ships them as
separate shared libraries (`.so` files) inside the application folder, so you can replace them with
your own build of a compatible Qt or PySide6 version.

- Qt: https://www.qt.io/  (source: https://download.qt.io/official_releases/qt/)
- PySide6: https://pypi.org/project/PySide6/  (source: https://code.qt.io/cgit/pyside/pyside-setup.git/)

This package also bundles asyncssh, the SSH library behind SSH tunnels, which is licensed under the
Eclipse Public License 2.0 (EPL-2.0) or the GNU General Public License v2 or later. Kelid uses it unmodified, as a
separate Python package inside the application folder, so you can replace it with another version.

- asyncssh: https://asyncssh.readthedocs.io/  (source: https://github.com/ronf/asyncssh)
- bcrypt (Apache-2.0, reads passphrase-protected OpenSSH keys): https://pypi.org/project/bcrypt/  (source: https://github.com/pyca/bcrypt)

The license text of every bundled Python package is in the `licenses/` folder next to this file.
