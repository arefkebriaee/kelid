import sys,json
sys.path.insert(0,'.')
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QTextCursor
from bidi_display import *
app=QApplication(sys.argv)
v=ValueViewer()
E=json.load(open('corpus.json'))['entries']
for m in INV_MODES:
    v.setInvisibleMode(m); v.mapped_copy=False; bad=0
    for e in E:
        t=''.join(map(chr,e['cps'])); v.setValue(t)
        c=v.textCursor(); c.select(QTextCursor.Document); v.setTextCursor(c)
        if v.createMimeDataFromSelection().text()!=t: bad+=1
    print(m,'stock copy inexact strings:',bad,'of',len(E))
