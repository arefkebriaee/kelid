# PyInstaller spec (onedir). Run from the repo root: pyinstaller packaging/kelid.spec
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

datas = [("../src/kelid/ui/assets/*.svg", "kelid/ui/assets")]     # icons used by the style sheet and the window
datas += copy_metadata("asyncssh") + copy_metadata("bcrypt")     # their licence files are then copied into licenses/ by build.sh
# keyring discovers its backends by entry point at run time, so import them explicitly
hidden = ["keyring.backends.SecretService", "keyring.backends.libsecret", "keyring.backends.fail",
          "keyring.backends.null", "secretstorage", "jeepney"]
# asyncssh imports its own optional modules by name at run time (sk_eddsa, gss_*, ...), which the analysis cannot see
hidden += collect_submodules("asyncssh")
# the app uses only these Qt modules; leave the rest of PySide6 out of the bundle
excludes = ["PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf", "PySide6.QtOpenGL",
            "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDBus", "PySide6.QtXml", "tkinter", "pytest"]

a = Analysis(["../src/kelid/__main__.py"], pathex=["../src"], datas=datas, hiddenimports=hidden, excludes=excludes)
# Host graphics-stack libraries must come from the system (they match its GPU drivers), and only the console/embedded
# Qt plugins (eglfs-kms), which a desktop never loads, ask for libgbm. A copy built on another system also drags in
# libwayland-server, which a clean desktop install does not have.
a.binaries = [b for b in a.binaries if not b[0].split("/")[-1].startswith(("libgbm.", "libdrm."))]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="kelid", console=False, strip=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="kelid", strip=False, upx=False)
