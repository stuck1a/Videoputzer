"""Prüft die Exportplanung mit echten ffmpeg-Läufen. Aufruf: python tests/test_media.py"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from vp import media as vp  # noqa: E402

TMP = os.path.join(tempfile.gettempdir(), "videoputzer-test")
os.makedirs(TMP, exist_ok=True)
M = vp.Mark


def make(name, vcodec, acodec, ext):
    p = os.path.join(TMP, name + ext)
    if not os.path.exists(p):
        subprocess.run([vp.FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=20",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=20",
                        "-vf", "drawbox=x=1000:y=40:w=200:h=80:color=red:t=fill:enable='between(t,3,6)+between(t,12,15)'",
                        "-af", "volume=0.05", "-c:v", vcodec, "-b:v", "2M", "-g", "60", "-c:a", acodec, "-b:a", "96k",
                        "-shortest", p], check=True)
    return p


def run_plan(plan):
    meas = None
    if plan.analysis:
        r = subprocess.run(plan.analysis, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]
        meas = vp.parse_loudnorm(r.stderr)
        assert meas, "keine loudnorm-Messwerte"
    r = subprocess.run(plan.final(meas), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-3000:]
    return plan.commit()  # tatsächlicher Zielpfad (weicht Kollisionen aus)


def lufs(p):
    r = subprocess.run([vp.FFMPEG, "-hide_banner", "-i", p, "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True)
    return [line.strip() for line in r.stderr.splitlines() if line.strip().startswith("I:")][-1]


fails = 0
for src in (make("h264", "libx264", "aac", ".mp4"), make("hevc", "libx265", "libopus", ".mkv")):
    info = vp.probe(src)
    kfs = vp.keyframes(src, info["start"])
    print(f"\n== {os.path.basename(src)}: {info['vcodec']}/{info['acodec']} {info['vbitrate']//1000} kbit/s, "
          f"{len(kfs)} Keyframes, {os.path.getsize(src)//1024} KB")
    cases = {
        "nur_schnitt": ([M(1, "intro", 0, 2.1), M(2, "cut", 8.0, 10.0)], None, False),
        "schnitt_laut": ([M(1, "outro", 17.0)], -16, False),
        "bildgenau": ([M(1, "intro", 0, 2.1)], None, True),
        "region": ([M(1, "region", 3.0, 6.0, [1000, 40, 200, 80])], -16, False),
        "crop_blur": ([M(1, "region", 3.0, 6.0, [0, 0, 300, 100]), M(2, "crop", 0, None, [100, 50, 1080, 620])], None, False),
    }
    for name, (marks, loud, exact) in cases.items():
        method = "blur" if "blur" in name else "delogo"
        out = os.path.join(TMP, f"out_{info['vcodec']}_{name}{info['ext']}")
        if os.path.exists(out):
            os.remove(out)  # Commit überschreibt nie, sonst nummeriert er weiter
        try:
            plan = vp.plan_export(src, out, info, marks, method, loud, (1.0, 1.0), kfs, exact, tmpdir=TMP)
            out = run_plan(plan)
            o = vp.probe(out)
            line = (f"{name:12} ok  {o['vcodec']}/{o['acodec']} {o['w']}x{o['h']} {o['dur']:.2f}s "
                    f"(erw. {plan.total:.2f}) {os.path.getsize(out)//1024} KB  reenc={plan.reencode}")
            if loud:
                line += "  " + lufs(out)
            assert o["vcodec"] == info["vcodec"], "Codec geändert"
            assert abs(o["dur"] - plan.total) < 0.6, "Dauer weicht ab"
            print(line, "|", plan.summary)
        except Exception as e:  # noqa: BLE001
            fails += 1
            print(f"{name:12} FEHLER: {e}")
    try:
        cmd = vp.plan_preview(src, os.path.join(TMP, "pv_before.mp4"), os.path.join(TMP, "pv_after.mp4"), info,
                              [M(1, "region", 3.0, 6.0, [1000, 40, 200, 80])], "blur", (1.0, 1.0), 2.0, 8.0)
        r = subprocess.run(cmd, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]
        print("vorschau     ok ", round(vp.probe(os.path.join(TMP, "pv_after.mp4"))["dur"], 2), "s")
    except Exception as e:  # noqa: BLE001
        fails += 1
        print("vorschau     FEHLER:", e)

print("\nFehler:", fails)
sys.exit(1 if fails else 0)
