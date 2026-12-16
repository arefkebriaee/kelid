# PyInstaller spec (onedir). Run from the repo root: pyinstaller packaging/kelid.spec
datas = [("../src/kelid/ui/assets/*.svg", "kelid/ui/assets")]     # icons used by the style sheet and the window
# keyring discovers its backends by entry point at run time, so import them explicitly
hidden = ["keyring.backends.SecretService", "keyring.backends.libsecret", "keyring.backends.fail",
          "keyring.backends.null", "secretstorage", "jeepney"]
# the app uses only these Qt modules; leave the rest of PySide6 out of the bundle
excludes = ["PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf", "PySide6.QtOpenGL",
            "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDBus", "PySide6.QtXml", "tkinter", "pytest"]

a = Analysis(["../src/kelid/__main__.py"], pathex=["../src"], datas=datas, hiddenimports=hidden, excludes=excludes)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="kelid", console=False, strip=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="kelid", strip=False, upx=False)
