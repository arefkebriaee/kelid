"""Finding probe: per-paragraph alignment in AUTO. Prints cursor x of the first char of an RTL and an LTR paragraph (viewport 600 px wide: ~580 = right aligned, ~26 = left aligned)."""
import sys
from PySide6.QtWidgets import *
from PySide6.QtGui import *
from PySide6.QtCore import Qt
app=QApplication(sys.argv)
def run(cls, how):
    v=cls(); v.resize(600,200); v.setReadOnly(True)
    o=v.document().defaultTextOption(); o.setTextDirection(Qt.LayoutDirectionAuto)
    if how=='opt': o.setAlignment(Qt.AlignRight)
    v.document().setDefaultTextOption(o)
    v.setPlainText("سلام\nhello")
    if how=='block':
        b=v.document().begin()
        while b.isValid():
            c=QTextCursor(b); bf=c.blockFormat(); bf.setAlignment(Qt.AlignRight); c.setBlockFormat(bf); b=b.next()
    v.grab()
    print(cls.__name__,how,[v.cursorRect(QTextCursor(b)).x() for b in [v.document().begin(), v.document().begin().next()]])
for c in (QPlainTextEdit,QTextEdit):
    for h in ('none','opt','block'): run(c,h)
