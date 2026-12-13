"""Optional QML leg: QtQuick TreeView over the SAME lazy KeyTreeModel (Python), measuring
expand of the 100k-child folder and scroll cost. Offscreen/software scene graph.
usage: qml_probe.py N"""
import os, sys, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen"); os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import Qt, QUrl, QTimer, QByteArray
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickView
from keygen import gen_chunks
from trees import MemTree
from keymodel import KeyTreeModel

QML = b"""
import QtQuick
import QtQuick.Controls
Item {
    width: 900; height: 700
    TreeView {
        id: tv
        objectName: "tv"
        anchors.fill: parent
        model: kmodel
        delegate: TreeViewDelegate { implicitHeight: 26 }
    }
}
"""

class M(KeyTreeModel):
    def roleNames(self):
        return {int(Qt.ItemDataRole.DisplayRole): QByteArray(b"display")}

n = int(sys.argv[1]) if len(sys.argv) > 1 else 300_000
app = QGuiApplication(sys.argv)
t = MemTree()
for ch in gen_chunks(n, 10_000):
    t.add_keys(ch)
m = M(t)
view = QQuickView(); view.setResizeMode(QQuickView.SizeRootObjectToView)
view.rootContext().setContextProperty("kmodel", m)
import tempfile
p = os.path.join(tempfile.mkdtemp(), "t.qml"); open(p, "wb").write(QML)
view.setSource(QUrl.fromLocalFile(p)); view.resize(900, 700); view.show()
def pump(s):
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < s:
        app.processEvents(); time.sleep(0.002)
pump(1.0)
if view.status() != QQuickView.Ready:
    print("QML errors:", [e.toString() for e in view.errors()]); sys.exit(1)
tv = view.rootObject().findChild(type(view.rootObject()), "tv") or view.rootObject().childItems()[0]
print("root rows", tv.property("rows"))
fid = t.find_child_folder(0, b"bulk")
row = m.index_for_fid(fid).row()   # row among root children == visible row while nothing is expanded
from PySide6.QtCore import QMetaObject, Q_ARG
for rep in range(3):
    t0 = time.perf_counter()
    QMetaObject.invokeMethod(tv, "expand", Qt.ConnectionType.DirectConnection, Q_ARG(int, row))
    pump(0.0); app.processEvents()
    t1 = time.perf_counter()
    print(f"expand({row}) 100k-child folder: {(t1 - t0) * 1000:.0f} ms (rows now {tv.property('rows')})", flush=True)
    t0 = time.perf_counter()
    QMetaObject.invokeMethod(tv, "collapse", Qt.ConnectionType.DirectConnection, Q_ARG(int, row))
    app.processEvents()
    print(f"collapse: {(time.perf_counter() - t0) * 1000:.0f} ms", flush=True)
os._exit(0)
