"""GUI-Smoke-Test: simuliert Bedienung und speichert Screenshots nach %TEMP%/videoputzer-test."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from PySide6.QtCore import QTimer, QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from vp import app as vpapp, theme  # noqa: E402

TMP = os.path.join(tempfile.gettempdir(), "videoputzer-test")
SRC = os.path.join(TMP, "h264.mp4")
app = QApplication(sys.argv)
theme.apply(app)
w = vpapp.MainWindow()
w.resize(1440, 900)
w.show()
app.processEvents()
w.grab().save(os.path.join(TMP, "gui_empty.png"))
if os.path.exists(w.project_path(SRC)):
    os.remove(w.project_path(SRC))
w.open_file(SRC)
log = []
frames = []
w.view.video.videoSink().videoFrameChanged.connect(lambda f: frames.append(f.startTime()))
steps = []


def at(ms):
    def deco(fn):
        steps.append((ms, fn))
        return fn
    return deco


@at(1500)
def hold_right():
    frames.clear()
    w.seek_to(3000)
    for i in range(45):  # 1,5 s gedrückt halten (Autorepeat ~30/s)
        QTimer.singleShot(i * 33, lambda: w.step(1))


@at(3500)
def check_seek():
    shown = len({f for f in frames})
    log.append(f"Spulen: {shown} verschiedene Bilder angezeigt, Position {w.now():.3f}s")
    assert shown >= 5, "Bild bleibt beim Spulen stehen"
    w.seek_to(4000)


@at(4200)
def mark():
    w.add_region(QRectF(1000, 40, 200, 80))
    w.seek_to(6200)


@at(4700)
def end_and_crop():
    w.set_end()
    w.crop()
    crop = next(m for m in w.marks if m.kind == "crop")
    crop.rect = [40, 30, 1200, 660]
    w.rebuild_items()
    w.commit("Rahmen geändert")
    w.seek_to(9000)
    w.toggle_cut()
    w.seek_to(10000)
    w.toggle_cut()
    log.append("Markierungen: " + ", ".join(f"{m.kind}:{m.start:.2f}-{m.end}" for m in w.marks))
    n = len(w.marks)
    w.undo()
    assert len(w.marks) == n and w.marks[-1].end is None, "Undo Stück-Ende"
    w.undo()
    assert len(w.marks) == n - 1, "Undo Stück-Anfang"
    w.redo()
    w.redo()
    assert len(w.marks) == n, "Redo"
    log.append(f"Undo/Redo ok, Verlauf {len(w.history)} Einträge")
    reg = next(m for m in w.marks if m.kind == "region")
    new = "box" if reg.method == "blur" else "blur"
    w.set_method(reg, new)
    assert reg.method == new and w.cards[reg.id].method_group.checkedButton().property("key") == new
    w.undo()
    assert w.mark_by_id(reg.id).method != new, "Undo Methode"
    w.redo()
    w.timeline.zoom(4, 4.5)
    w.select(reg.id)
    assert w.mode == "overlay" and w.cards[reg.id].body.isVisible(), "Karte aufgeklappt"
    w.seek_to(4500)


@at(5500)
def shot1():
    w.grab().save(os.path.join(TMP, "gui_main.png"))
    log.append("Ergebnis: " + " | ".join(v.text() for _, v in w.res.values() if v.isVisible()))
    w.preview()


@at(12000)
def shot2():
    d = w.preview_dlg
    assert d and d.isVisible(), "Vorschau nicht geöffnet"
    d.player.pause()
    d.player.setPosition(1500)


@at(12800)
def shot_after():
    d = w.preview_dlg
    d.grab().save(os.path.join(TMP, "gui_preview_nachher.png"))
    d.btn_before.click()


@at(13800)
def shot_before():
    d = w.preview_dlg
    d.grab().save(os.path.join(TMP, "gui_preview_vorher.png"))
    log.append("Vorschau ok: " + d.lbl.text())
    d.close()
    # Bearbeiten-Dialog: Werte lesen ohne exec
    m = next(m for m in w.marks if m.kind == "region")
    dlg = vpapp.EditMarkDialog(w, m, w.info, w.scale(), w.now())
    dlg.grab().save(os.path.join(TMP, "gui_edit.png"))
    log.append(f"Edit-Dialog Werte: {dlg.values()}")
    w.toggle_play()


@at(14800)
def crop_mode():
    w.toggle_play()
    w.detect_borders()
    assert w.mode == "crop" and w.btn_detect.isVisible() and not w.btn_end.isVisible(), "Modus Zuschneiden"


@at(16500)
def shot_crop():
    w.grab().save(os.path.join(TMP, "gui_crop.png"))
    log.append("Ränder: " + w.statusBar().currentMessage())
    w.toggle_play()


@at(17500)
def done():
    log.append(f"Klick-Toggle: Zustand {w.player.playbackState()}")
    w.toggle_play()
    os.remove(w.project_file())
    w.path = None
    for line in log:
        print(line)
    app.quit()


for ms, fn in steps:
    def safe(fn=fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            print("FEHLER", fn.__name__, e)
            app.exit(1)
    QTimer.singleShot(ms, safe)
sys.exit(app.exec())
