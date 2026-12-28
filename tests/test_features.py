"""Funktionale Tests: Batch-Lautstärke, Bibliothek, Overlay-Suche (ohne KI).
Aufruf: python tests/test_features.py
Erzeugt synthetische Videos in %TEMP%/videoputzer-test und prüft echte Ergebnisse.
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from vp import media, batch, overlay_scan  # noqa: E402
from vp.library import LibraryClip, Insert, build_timeline, timeline_duration  # noqa: E402

TMP = os.path.join(tempfile.gettempdir(), "videoputzer-test")
os.makedirs(TMP, exist_ok=True)
fails = 0


def check(name, fn):
    global fails
    try:
        detail = fn()
        print(f"{name:28} ok  {detail or ''}")
    except Exception as e:  # noqa: BLE001
        fails += 1
        import traceback
        traceback.print_exc()
        print(f"{name:28} FEHLER: {e}")


def make(name, args):
    p = os.path.join(TMP, name)
    if not os.path.exists(p):
        subprocess.run([media.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *args, p], check=True)
    return p


def lufs(p):
    r = subprocess.run([media.FFMPEG, "-hide_banner", "-i", p, "-af", "ebur128", "-f", "null", "-"],
                       capture_output=True, text=True)
    line = [l.strip() for l in r.stderr.splitlines() if l.strip().startswith("I:")][-1]
    return float(line.split()[1])


def run_plan(plan):
    meas = None
    if plan.analysis:
        r = subprocess.run(plan.analysis, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]
        meas = media.parse_loudnorm(r.stderr)
        assert meas, "keine loudnorm-Messwerte"
    r = subprocess.run(plan.final(meas), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-3000:]


# ------------------------------------------------------------------ Testmedien
quiet = make("feat_quiet.mp4", ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=6",
                                "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                                "-af", "volume=0.02", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                                "-c:a", "aac", "-shortest"])
loud = make("feat_loud.mp4", ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=6",
                              "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                              "-af", "volume=0.9", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                              "-c:a", "aac", "-shortest"])
silent = make("feat_noaudio.mp4", ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=15:duration=3",
                                   "-c:v", "libx264", "-pix_fmt", "yuv420p"])
clip = make("feat_clip.mp4", ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=15:duration=4",
                              "-f", "lavfi", "-i", "sine=frequency=880:duration=4",
                              "-af", "volume=0.5", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                              "-c:a", "aac", "-shortest"])
pan = "crop=640:360:'mod(t*50,640)':180"
with_overlay = make("feat_overlay.mp4",
                    ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25:duration=12",
                     "-vf", pan + ",drawbox=x=480:y=20:w=120:h=50:color=white:t=fill"
                                  ":enable='between(t,3,9)'",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p"])
without_overlay = make("feat_clean.mp4",
                       ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25:duration=12",
                        "-vf", pan, "-c:v", "libx264", "-pix_fmt", "yuv420p"])


# ------------------------------------------------------------------ 1. Batch
def test_batch():
    outdir = os.path.join(TMP, "feat_batch_out")
    os.makedirs(outdir, exist_ok=True)
    for f in os.listdir(outdir):
        os.remove(os.path.join(outdir, f))
    items = batch.plan_batch([quiet, loud, silent], outdir, -16)
    assert items[2].skip == "keine Tonspur", items[2].skip
    results = []
    for item in items[:2]:
        assert item.plan and item.out.endswith("_normalisiert.mp4"), item.out
        run_plan(item.plan)
        got = lufs(item.out)
        results.append(f"{item.name} -> {got:.1f} LUFS")
        assert abs(got - (-16)) <= 1.0, f"{item.name}: {got} LUFS statt -16"
        assert media.probe(item.out)["vcodec"] == "h264"
    # Zweiter Lauf überschreibt nichts, sondern nummeriert
    again = batch.plan_batch([quiet], outdir, -16)
    assert again[0].out.endswith("_normalisiert_2.mp4"), again[0].out
    return "; ".join(results) + "; ohne Ton übersprungen; kein Überschreiben"


check("batch_lautstaerke", test_batch)


# ------------------------------------------------------------------ 2. Bibliothek
def test_timeline():
    cinfo = media.probe(clip)
    ins = Insert(LibraryClip(1, clip, 1.0, 3.0, at=2.0), cinfo)
    segs = build_timeline([(0.0, 6.0)], [ins])
    assert [s[0] for s in segs] == ["main", "clip", "main"], segs
    assert abs(timeline_duration(segs) - 8.0) < 0.01
    # Position in herausgeschnittenem Stück rutscht ans nächste behaltene Stück
    segs = build_timeline([(0.0, 2.0), (4.0, 6.0)],
                          [Insert(LibraryClip(2, clip, 0.0, 1.0, at=3.0), cinfo)])
    assert [s[0] for s in segs] == ["main", "clip", "main"], segs
    assert segs[2][1] == 4.0
    return "Segmentfolge + Ausweichen bei Schnitt ok"


check("bibliothek_timeline", test_timeline)


def test_library_export():
    info, cinfo = media.probe(quiet), media.probe(clip)
    ins = [Insert(LibraryClip(1, clip, 1.0, 3.0, at=2.0), cinfo)]
    out = os.path.join(TMP, "feat_with_clip.mp4")
    plan = media.plan_export(quiet, out, info, [], "delogo", -16, (1.0, 1.0), None,
                             exact=False, inserts=ins)
    assert abs(plan.total - 8.0) < 0.01, plan.total
    run_plan(plan)
    o = media.probe(out)
    assert (o["w"], o["h"]) == (640, 360), o
    assert abs(o["dur"] - 8.0) < 0.4, o["dur"]
    assert abs(o["fps"] - 25) < 1, o["fps"]
    return f"640x360, {o['dur']:.2f}s (6s Haupt + 2s Clip), {o['fps']:.0f} fps, {lufs(out):.1f} LUFS"


check("bibliothek_export", test_library_export)


def test_library_noaudio_clip():
    info = media.probe(quiet)
    ins = [Insert(LibraryClip(1, silent, 0.0, 2.0, at=6.0), media.probe(silent))]
    out = os.path.join(TMP, "feat_with_silent_clip.mp4")
    plan = media.plan_export(quiet, out, info, [], "delogo", None, (1.0, 1.0), None,
                             exact=False, inserts=ins)
    run_plan(plan)
    o = media.probe(out)
    assert o["audio"] and abs(o["dur"] - 8.0) < 0.4, o
    return f"Clip ohne Ton -> Stille, {o['dur']:.2f}s, Tonspur vorhanden"


check("bibliothek_clip_ohne_ton", test_library_noaudio_clip)


# ------------------------------------------------------------------ 3. Overlay-Suche
def test_overlay_found():
    cands = overlay_scan.scan(with_overlay, media.probe(with_overlay))
    assert cands, "kein Kandidat gefunden"
    c = cands[0]
    x, y, w, h = c.rect
    # Wahres Rechteck: 480,20,120,50 von 3s bis 9s; Toleranz für Raster/Abtastung
    assert abs(x - 480) <= 40 and abs(y - 20) <= 24, c.rect
    assert abs(w - 120) <= 56 and abs(h - 50) <= 32, c.rect
    assert abs(c.start - 3.0) <= 1.0 and abs(c.end - 9.0) <= 1.0, (c.start, c.end)
    return f"Rechteck {c.rect}, {c.start:.1f}-{c.end:.1f}s (wahr: [480,20,120,50], 3-9s)"


check("overlay_gefunden", test_overlay_found)


def test_overlay_none():
    cands = overlay_scan.scan(without_overlay, media.probe(without_overlay))
    assert cands == [], f"Fehltreffer: {cands}"
    return "bewegter Hintergrund ohne Overlay -> keine Vorschläge"


check("overlay_kein_fehltreffer", test_overlay_none)


print("\nFehler:", fails)
sys.exit(1 if fails else 0)
