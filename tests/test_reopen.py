"""Regressionstest: zweites Video gleicher Auflösung öffnen -> Videogröße muss bekannt sein."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from vp import app as vpapp  # noqa: E402

TMP = os.path.join(tempfile.gettempdir(), "videoputzer-test")
A = os.path.join(TMP, "h264.mp4")
B = os.path.join(TMP, "out_h264_region.mp4")  # aus test_media.py, ebenfalls 1280x720
app = QApplication(sys.argv)
w = vpapp.MainWindow()
w.show()
w.open_file(A)
result = {}


def second():
    result["first"] = w.native
    w.open_file(B)
    result["after_open"] = w.native


def check():
    result["second"] = w.native
    w.crop()
    result["crop_item"] = any(m.kind == "crop" for m in w.marks) and bool(w.items)
    for p in (A, B):
        w.path = p
        try:
            os.remove(w.project_file())
        except OSError:
            pass
    w.path = None
    print(result)
    ok = result["first"] is not None and result["second"] is not None and result["crop_item"]
    print("OK" if ok else "FEHLER")
    app.exit(0 if ok else 1)


QTimer.singleShot(2000, second)
QTimer.singleShot(4500, check)
sys.exit(app.exec())
