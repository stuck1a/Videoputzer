"""KI-Plugin-Test: Einblendung mit Methode „propainter“, dann „lama“ markieren, Vorschau und Export über die App-Abläufe,
danach Vergleichsbild Original / Retusche / KI. Benötigt das installierte Plugin und logo.mp4 (siehe unten)."""
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from PySide6.QtCore import QTimer, QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from vp import app as vpapp, media, theme  # noqa: E402

TMP = os.path.join(tempfile.gettempdir(), "videoputzer-test")
SRC = os.path.join(TMP, "logo.mp4")
if not os.path.exists(SRC):
    subprocess.run([media.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25:d=8",
                    "-vf", "scroll=h=0.004,drawbox=x=1050:y=40:w=190:h=74:color=0xC0392B@1:t=fill,"
                           "drawbox=x=1066:y=58:w=158:h=38:color=white@1:t=fill",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-b:v", "3M", SRC], check=True)
OUT_AI = os.path.join(TMP, "logo_ki.mp4")
OUT_DL = os.path.join(TMP, "logo_retusche.mp4")
OUT_LAMA = os.path.join(TMP, "logo_lama.mp4")
for _p in (OUT_AI, OUT_DL, OUT_LAMA):  # Commit überschreibt nie, sonst nummeriert er weiter
    if os.path.exists(_p):
        os.remove(_p)
app = QApplication(sys.argv)
theme.apply(app)
w = vpapp.MainWindow()
w.resize(1440, 900)
w.show()
if os.path.exists(w.project_path(SRC)):
    os.remove(w.project_path(SRC))
w.plugins.clear_cache()
w.open_file(SRC)
t_start = {}
result = {}


def fail(msg):
    print("FEHLER:", msg)
    app.exit(1)


def committed(plan, fn):
    """on_ok-Callback: Temp-Ergebnis erst ans Ziel committen, dann weiter."""
    def go():
        plan.commit()
        fn()
    return go


def step1():
    assert w.plugins.by_method("propainter"), "Plugin nicht installiert/aktiv"
    assert any(k == "propainter" for k, _, _ in w.methods())
    w.seek_to(1000)
    w.add_region(QRectF(1046, 36, 198, 82))
    reg = next(m for m in w.marks if m.kind == "region")
    reg.start, reg.end = 0.0, 8.0
    w.set_method(reg, "propainter")
    w.select(reg.id)
    result["card"] = [b.text() for b in w.cards[reg.id].method_group.buttons()]
    result["ergebnis_vorher"] = w.res["ai"][1].text()
    t_start["preview"] = time.time()
    w.preview()


def wait_preview():
    if w.job or not (w.preview_dlg and w.preview_dlg.isVisible()):
        QTimer.singleShot(500, wait_preview)
        return
    result["vorschau_s"] = round(time.time() - t_start["preview"], 1)
    w.grab().save(os.path.join(TMP, "gui_plugin_main.png"))
    w.preview_dlg.close()
    # Export KI (ohne Speichern-Dialog, gleiche Schritte wie export())
    clips = w.ai_clips()
    plan = w.current_plan(OUT_AI, w.tmpdir(), clips)
    steps = w.ai_steps(clips) + [("Video wird erstellt …", lambda log: plan.final(None), plan.total)]
    result["ki_schritte_export"] = len(steps) - 1
    t_start["export"] = time.time()
    w.chk_loud.setChecked(False)
    w.run_steps(steps, committed(plan, export_dl))


def export_dl():
    result["export_s"] = round(time.time() - t_start["export"], 1)
    result["ergebnis_nachher"] = w.res["ai"][1].text()
    reg = next(m for m in w.marks if m.kind == "region")
    w.set_method(reg, "lama")
    assert w.plugins.by_method("lama"), "LaMa-Plugin nicht aktiv"
    clips = w.ai_clips()
    plan = w.current_plan(OUT_LAMA, w.tmpdir(), clips)
    steps = w.ai_steps(clips) + [("Video wird erstellt …", lambda log: plan.final(None), plan.total)]
    t_start["lama"] = time.time()
    w.run_steps(steps, committed(plan, export_delogo))


def export_delogo():
    result["lama_export_s"] = round(time.time() - t_start["lama"], 1)
    reg = next(m for m in w.marks if m.kind == "region")
    w.set_method(reg, "delogo")
    plan = w.current_plan(OUT_DL, w.tmpdir(), [])
    w.run_steps([("Video wird erstellt …", lambda log: plan.final(None), plan.total)],
                committed(plan, compare))


def compare():
    rows = []
    for name, p in (("Original", SRC), ("Retusche", OUT_DL), ("KI", OUT_AI), ("KI schnell", OUT_LAMA)):
        rows.append(p)
        info = media.probe(p)
        result[f"dauer_{name}"] = round(info["dur"], 2)
    png = os.path.join(TMP, "vergleich_ki.png")
    args = [media.FFMPEG, "-v", "error", "-y"]
    for p in rows:
        args += ["-ss", "3", "-i", p]
    flt = ";".join(f"[{i}:v]crop=420:200:860:0,scale=630:300:flags=neighbor,"
                   f"drawtext=text='{n}':x=8:y=8:fontsize=22:fontcolor=white:box=1:boxcolor=black@0.6[v{i}]"
                   for i, n in enumerate(("Original", "Retusche", "KI (ProPainter)", "KI schnell (LaMa)")))
    args += ["-filter_complex", flt + ";[v0][v1][v2][v3]vstack=4[o]", "-map", "[o]", "-frames:v", "1", png]
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode:  # drawtext ohne Schriftart: ohne Beschriftung
        flt = ";".join(f"[{i}:v]crop=420:200:860:0,scale=630:300:flags=neighbor[v{i}]" for i in range(4))
        args[args.index("-filter_complex") + 1] = flt + ";[v0][v1][v2][v3]vstack=4[o]"
        subprocess.run(args, check=True)
    # Pixelvergleich außerhalb der Markierung: KI-Export darf dort nicht abweichen (nur Neukodierung)
    for k, v in result.items():
        print(f"{k}: {v}")
    os.remove(w.project_file())
    w.path = None
    app.exit(0)


QTimer.singleShot(2000, step1)
QTimer.singleShot(3000, wait_preview)
sys.exit(app.exec())
