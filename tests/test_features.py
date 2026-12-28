"""Funktionale Tests: Batch-Lautstärke, Bibliothek, Overlay-Suche (ohne KI).
Aufruf: python tests/test_features.py
Erzeugt synthetische Videos in %TEMP%/videoputzer-test und prüft echte Ergebnisse.
"""
import json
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
    """Plan ausführen und committen; liefert den tatsächlichen Zielpfad."""
    meas = None
    if plan.analysis:
        r = subprocess.run(plan.analysis, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]
        meas = media.parse_loudnorm(r.stderr)
        assert meas, "keine loudnorm-Messwerte"
    r = subprocess.run(plan.final(meas), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-3000:]
    return plan.commit()


def fresh(name):
    """Zielpfad in TMP, ggf. Altstand entfernen (Commit überschreibt nie;
    auch nummerierte Ausweich- und Sicherungsdateien früherer Läufe)."""
    p = os.path.join(TMP, name)
    base, ext = os.path.splitext(p)
    for cand in [p] + [f"{base}_{n}{ext}" for n in range(2, 6)] + \
            [f"{base}_sicherung{ext}"] + [f"{base}_sicherung_{n}{ext}" for n in range(2, 6)]:
        if os.path.exists(cand):
            os.remove(cand)
    return p


def stream_dur(path, kind):
    r = subprocess.run([media.FFPROBE, "-v", "error", "-show_streams", "-of", "json", path],
                       capture_output=True, text=True)
    s = next(s for s in json.loads(r.stdout)["streams"] if s["codec_type"] == kind)
    return float(s["duration"])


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
# Clip, dessen Ton (1 s) deutlich kürzer ist als sein Bild (4 s)
short_audio_clip = make("feat_clip_short_audio.mp4",
                        ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=4",
                         "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
                         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"])
# Wie short_audio_clip, aber MKV: ffprobe liefert dort keine Audio-Dauer
# (adur=0), obwohl die Tonspur nach 1 s endet (Review-Finding)
short_audio_mkv = make("feat_clip_short_audio.mkv",
                       ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=4",
                        "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"])
# Dasselbe Overlay zweimal: 3-7 s und 12-16 s (schnellerer Pan, damit der
# Hintergrund an beiden Stellen ausreichend bewegt ist)
overlay_twice = make("feat_overlay_twice.mp4",
                     ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25:duration=20",
                      "-vf", "crop=640:360:'mod(t*120,640)':180"
                             ",drawbox=x=480:y=20:w=120:h=50:color=white:t=fill"
                             ":enable='between(t,3,7)+between(t,12,16)'",
                      "-c:v", "libx264", "-pix_fmt", "yuv420p"])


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
        item.out = run_plan(item.plan)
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
    out = fresh("feat_with_clip.mp4")
    plan = media.plan_export(quiet, out, info, [], "delogo", -16, (1.0, 1.0), None,
                             exact=False, inserts=ins)
    assert abs(plan.total - 8.0) < 0.01, plan.total
    out = run_plan(plan)
    o = media.probe(out)
    assert (o["w"], o["h"]) == (640, 360), o
    assert abs(o["dur"] - 8.0) < 0.4, o["dur"]
    assert abs(o["fps"] - 25) < 1, o["fps"]
    return f"640x360, {o['dur']:.2f}s (6s Haupt + 2s Clip), {o['fps']:.0f} fps, {lufs(out):.1f} LUFS"


check("bibliothek_export", test_library_export)


def test_library_noaudio_clip():
    info = media.probe(quiet)
    ins = [Insert(LibraryClip(1, silent, 0.0, 2.0, at=6.0), media.probe(silent))]
    out = fresh("feat_with_silent_clip.mp4")
    plan = media.plan_export(quiet, out, info, [], "delogo", None, (1.0, 1.0), None,
                             exact=False, inserts=ins)
    out = run_plan(plan)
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


# ------------------------------------------------- 4. Review-Regressionen
def test_insert_short_audio():
    """Clip-Ton kürzer als Clip-Bild: auf Clip-Dauer padden (auch Analyse)."""
    info, cinfo = media.probe(quiet), media.probe(short_audio_clip)
    ins = [Insert(LibraryClip(1, short_audio_clip, 0.0, 4.0, at=2.0), cinfo)]
    plan = media.plan_export(quiet, fresh("feat_short_audio.mp4"), info, [],
                             "delogo", -16, (1.0, 1.0), None, exact=False, inserts=ins)
    out = run_plan(plan)  # inkl. Lautheits-Analyse über denselben Graphen
    assert abs(stream_dur(out, "audio") - 10.0) < 0.4, stream_dur(out, "audio")
    # Insert-Bereich komplett hinter dem Ton-Ende (2-4 s, Ton endet bei 1 s)
    ins = [Insert(LibraryClip(2, short_audio_clip, 2.0, 4.0, at=2.0), cinfo)]
    plan = media.plan_export(quiet, fresh("feat_short_audio_late.mp4"), info, [],
                             "delogo", -16, (1.0, 1.0), None, exact=False, inserts=ins)
    out = run_plan(plan)
    assert abs(stream_dur(out, "audio") - 8.0) < 0.4, stream_dur(out, "audio")
    return "1s Ton in 4s Clip -> Tonspur 10s (6+4); Bereich hinter Ton-Ende -> 8s"


check("insert_ton_gepaddet", test_insert_short_audio)


def test_insert_multichannel():
    """5.1-Hauptvideo behält Layout, Mono-Insert wird normalisiert."""
    if "ac3" not in media.encoders():
        return "übersprungen (kein ac3-Encoder)"
    main = make("feat_main_51.mkv",
                ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=4",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                 "-af", "pan=5.1|c0=c0|c1=c0|c2=c0|c3=c0|c4=c0|c5=c0",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "ac3"])
    info = media.probe(main)
    assert info["ach"] == 6 and info["alayout"].startswith("5.1"), info
    ins = [Insert(LibraryClip(1, clip, 0.0, 2.0, at=2.0), media.probe(clip)),
           Insert(LibraryClip(2, silent, 0.0, 1.0, at=4.0), media.probe(silent))]
    plan = media.plan_export(main, fresh("feat_51_insert.mkv"), info, [],
                             "delogo", -16, (1.0, 1.0), None, exact=False, inserts=ins)
    o = media.probe(run_plan(plan))
    assert o["ach"] == 6 and o["alayout"].startswith("5.1"), o
    return f"5.1 bleibt 5.1 ({o['alayout']}, {o['ach']} Kanäle) trotz Mono-/Stille-Insert + Loudnorm"


check("insert_multichannel", test_insert_multichannel)


def test_insert_10bit():
    """10-Bit-Hauptvideo wird beim Insert nicht auf 8 Bit konvertiert."""
    if "libx265" not in media.encoders():
        return "übersprungen (kein libx265-Encoder)"
    main = make("feat_main_10bit.mkv",
                ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=4",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                 "-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-profile:v", "main10",
                 "-c:a", "aac", "-shortest"])
    info = media.probe(main)
    assert info["pix_fmt"] == "yuv420p10le", info
    ins = [Insert(LibraryClip(1, clip, 0.0, 2.0, at=2.0), media.probe(clip))]
    plan = media.plan_export(main, fresh("feat_10bit_insert.mkv"), info, [],
                             "delogo", None, (1.0, 1.0), None, exact=False, inserts=ins)
    o = media.probe(run_plan(plan))
    assert o["pix_fmt"] == "yuv420p10le", o
    return f"yuv420p10le bleibt erhalten ({o['profile']})"


check("insert_10bit", test_insert_10bit)


def test_overlay_recurring():
    """Wiederkehrendes identisches Overlay: beide Intervalle vorschlagen."""
    cands = overlay_scan.scan(overlay_twice, media.probe(overlay_twice))
    spans = [(c.start, c.end) for c in cands]
    assert len(cands) == 2, spans
    assert abs(cands[0].start - 3.0) <= 1.0 and abs(cands[0].end - 7.0) <= 1.0, spans
    assert abs(cands[1].start - 12.0) <= 1.0 and abs(cands[1].end - 16.0) <= 1.0, spans
    return f"beide Auftritte gefunden: {spans} (wahr: 3-7, 12-16)"


check("overlay_wiederkehrend", test_overlay_recurring)


def test_overlay_dedup_time():
    """Dedup nur bei räumlicher UND zeitlicher Überlappung."""
    cand = overlay_scan.Candidate
    marks = [media.Mark(1, "region", 3.0, 7.0, [480, 20, 120, 50])]
    cands = [cand([480, 20, 120, 50], 12.0, 16.0),   # gleiche Stelle, andere Zeit -> neu
             cand([480, 20, 120, 50], 5.0, 9.0),     # überlappt Markierung -> Duplikat
             cand([480, 20, 120, 50], 7.0, 11.0),    # grenzt nur an -> neu
             cand([10, 200, 120, 50], 5.0, 9.0)]     # andere Stelle, gleiche Zeit -> neu
    fresh = overlay_scan.filter_marked(cands, marks, (1.0, 1.0), 20.0)
    assert [(c.start, c.end) for c in fresh] == [(12.0, 16.0), (7.0, 11.0), (5.0, 9.0)], fresh
    # Offene Markierung (kein Ende) reicht bis zum Videodende
    marks = [media.Mark(1, "region", 10.0, None, [480, 20, 120, 50])]
    fresh = overlay_scan.filter_marked(cands[:1], marks, (1.0, 1.0), 20.0)
    assert fresh == [], fresh
    return "andere Zeit bleibt Vorschlag, Zeitüberlappung wird verworfen"


check("overlay_dedup_zeit", test_overlay_dedup_time)


def test_batch_late_collision():
    """Spät angelegte Zieldatei wird nie überschrieben; Abbruch räumt auf."""
    outdir = os.path.join(TMP, "feat_batch_collision")
    os.makedirs(outdir, exist_ok=True)
    for f in os.listdir(outdir):
        os.remove(os.path.join(outdir, f))
    item = batch.plan_batch([quiet], outdir, -16)[0]
    steps = batch.steps_for(item)
    r = subprocess.run(steps[0][1], capture_output=True, text=True)  # Analyse
    assert r.returncode == 0, r.stderr[-2000:]
    sentinel = b"SENTINEL-nicht-ueberschreiben"
    with open(item.out, "wb") as f:  # Datei taucht erst nach der Planung auf
        f.write(sentinel)
    r = subprocess.run(steps[1][1](r.stderr), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-3000:]
    planned = item.out
    batch.commit(item)
    with open(planned, "rb") as f:
        assert f.read() == sentinel, "Sentinel wurde überschrieben"
    assert item.out != planned and item.out.endswith("_normalisiert_2.mp4"), item.out
    assert media.probe(item.out)["audio"]
    assert not [f for f in os.listdir(outdir) if ".videoputzer-" in f], os.listdir(outdir)
    # Abbruch nach final()-Start: Temp-Datei wird entfernt, kein Ziel angelegt
    item2 = batch.plan_batch([quiet], outdir, -16)[0]
    steps = batch.steps_for(item2)
    r = subprocess.run(steps[0][1], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    tmp = steps[1][1](r.stderr)[-1]
    assert os.path.exists(tmp) and tmp != item2.out
    batch.discard(item2)
    assert not os.path.exists(tmp) and not os.path.exists(item2.out)
    with open(planned, "rb") as f:
        assert f.read() == sentinel
    return "Sentinel intakt, Ausgabe wich auf _2 aus; Abbruch ohne Temp-Rest"


check("batch_spaete_kollision", test_batch_late_collision)


def test_batch_dialog():
    """Abschlussbericht bleibt stehen; reject()/Fenster-X stoppen die Queue."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from vp.dialogs import BatchLoudnormDialog
    app = QApplication.instance() or QApplication(sys.argv)
    dlg = BatchLoudnormDialog(None, [(-16, "-16 LUFS")], -16, TMP, "*.mp4")
    dlg.paths = [quiet]
    dlg._results = ["feat_quiet.mp4: fertig"]
    dlg._queue = []
    dlg._next()
    assert dlg.status.text().startswith("Fertig."), dlg.status.text()
    assert "feat_quiet.mp4: fertig" in dlg.status.text()
    assert dlg.btn_start.isEnabled()

    class FakeJob:
        canceled = False

        def cancel(self):
            self.canceled = True

    for close in ("reject", "close"):
        d = BatchLoudnormDialog(None, [(-16, "-16 LUFS")], -16, TMP, "*.mp4")
        job = FakeJob()
        d.job, d._queue, d._steps = job, [object()], [object()]
        if close == "reject":
            d.reject()
        else:
            d.show()
            d.close()
        assert job.canceled and d._queue == [] and d._steps == [], close
    return "Bericht bleibt stehen; Escape/X brechen Job + Queue ab"


check("batch_dialog_bericht_abbruch", test_batch_dialog)


def test_insert_unknown_adur():
    """Insert hinter Ton-Ende bei unbekannter Audio-Dauer (adur=0, MKV):
    kein ffmpeg-Abbruch, Segment wird Stille; vorhandener Ton bleibt."""
    info, cinfo = media.probe(quiet), media.probe(short_audio_mkv)
    cinfo["adur"] = 0.0  # unbekannt, wie ffprobe es bei MKV liefert
    ins = [Insert(LibraryClip(1, short_audio_mkv, 2.0, 4.0, at=2.0), cinfo)]
    plan = media.plan_export(quiet, fresh("feat_adur0_late.mp4"), info, [],
                             "delogo", -16, (1.0, 1.0), None, exact=False, inserts=ins)
    out = run_plan(plan)  # inkl. Lautheits-Analyse über denselben Graphen
    assert abs(stream_dur(out, "audio") - 8.0) < 0.4, stream_dur(out, "audio")
    # Bereich mit Ton (0-2 s, Ton endet bei 1 s): Ton muss erhalten bleiben
    ins = [Insert(LibraryClip(2, short_audio_mkv, 0.0, 2.0, at=2.0), cinfo)]
    plan = media.plan_export(quiet, fresh("feat_adur0_early.mp4"), info, [],
                             "delogo", None, (1.0, 1.0), None, exact=False, inserts=ins)
    out = run_plan(plan)
    r = subprocess.run([media.FFMPEG, "-hide_banner", "-i", out, "-af",
                        "atrim=start=2:end=3,volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True)
    mean = [l for l in r.stderr.splitlines() if "mean_volume" in l]
    assert mean and float(mean[0].split("mean_volume:")[1].split()[0]) > -50, mean
    return "adur=0 + Insert hinter Ton-Ende -> 8s Stille-Segment; Ton davor erhalten"


check("insert_adur_unbekannt", test_insert_unknown_adur)


def _write(path, data):
    with open(path, "wb") as f:
        f.write(data)


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _plan_with_tmp(out, data=b"EXPORT", **kw):
    plan = media.Plan(out, **kw)
    _write(plan._reserve_tmp(), data)
    return plan


def test_commit_overwrite_identity():
    """Bestätigtes Überschreiben mit abgesicherter Sicherung: Die
    verdrängte Datei bleibt als _sicherung erhalten (ggf. nummeriert);
    eine nach der Bestätigung ersetzte Datei (Dialog-Race) bleibt
    stehen und der Export weicht nummeriert aus."""
    out = fresh("feat_commit_identity.mp4")
    for p in (out.replace(".mp4", "_sicherung.mp4"), out.replace(".mp4", "_sicherung_2.mp4"),
              out.replace(".mp4", "_2.mp4")):
        if os.path.exists(p):
            os.remove(p)
    _write(out, b"ALT")
    identity = media.file_identity(out)
    assert identity is not None
    plan = _plan_with_tmp(out, b"NEU", overwrite=True, overwrite_identity=identity)
    assert plan.commit() == out
    assert _read(out) == b"NEU"
    assert plan.backup == out.replace(".mp4", "_sicherung.mp4"), plan.backup
    assert _read(plan.backup) == b"ALT", "Sicherung der verdrängten Datei fehlt"
    # Erneut überschreiben: nächste Sicherung nummeriert, alte bleibt
    plan = _plan_with_tmp(out, b"NEUER", overwrite=True,
                          overwrite_identity=media.file_identity(out))
    assert plan.commit() == out and _read(out) == b"NEUER"
    assert plan.backup == out.replace(".mp4", "_sicherung_2.mp4"), plan.backup
    assert _read(plan.backup) == b"NEU"
    assert _read(out.replace(".mp4", "_sicherung.mp4")) == b"ALT"
    # Datei wird während/nach der Bestätigung ersetzt (Sentinel):
    # Identität vor der Rückfrage gilt, Sentinel wird nicht überschrieben
    identity = media.file_identity(out)
    plan = _plan_with_tmp(out, overwrite=True, overwrite_identity=identity)
    _write(out, b"SENTINEL-nicht-ueberschreiben")
    actual = plan.commit()
    assert _read(out) == b"SENTINEL-nicht-ueberschreiben", "Sentinel überschrieben"
    assert actual == out.replace(".mp4", "_2.mp4"), actual
    assert _read(actual) == b"EXPORT" and plan.backup is None
    # overwrite ohne bestätigte Identität überschreibt nie eine Datei
    plan = _plan_with_tmp(out, b"EXPORT2", overwrite=True, overwrite_identity=None)
    actual = plan.commit()
    assert _read(out) == b"SENTINEL-nicht-ueberschreiben"
    assert actual == out.replace(".mp4", "_3.mp4") and _read(actual) == b"EXPORT2", actual
    # Datei taucht erst nach dem Speichern-Dialog auf (kein Überschreiben
    # bestätigt): bleibt stehen, Export weicht aus
    out2 = fresh("feat_commit_dialog_race.mp4")
    plan = _plan_with_tmp(out2, overwrite=False, overwrite_identity=None)
    _write(out2, b"SPAET-ANGELEGT")
    actual = plan.commit()
    assert _read(out2) == b"SPAET-ANGELEGT"
    assert actual == out2.replace(".mp4", "_2.mp4") and _read(actual) == b"EXPORT", actual
    return "Sicherung erhalten + nummeriert; Dialog-Race-Sentinel intakt, Export wich aus"


check("commit_overwrite_sicherung", test_commit_overwrite_identity)


def test_commit_race_window():
    """Commit-Race im TOCTOU-Fenster: Die bestätigte Datei wird genau
    zwischen Vorab-Prüfung und Sicherungs-Verschiebung durch eine
    unbekannte ersetzt. Sie darf nicht verloren gehen: verifiziert
    zurückgestellt, Export nummeriert. Blockiert eine dritte Datei die
    Rückstellung, bleibt die unbekannte als Sicherung erhalten."""
    real_rename = media._rename_noreplace

    def swap_then_rename(sentinel):
        done = []

        def wrapper(src, dst):
            if not done:  # erster Rename = Verschiebung in die Sicherung
                done.append(True)
                staging = src + ".race-staging"
                _write(staging, sentinel)
                os.replace(staging, src)  # unbekannte Datei ins Race-Fenster
            return real_rename(src, dst)
        return wrapper

    out = fresh("feat_commit_race.mp4")
    _write(out, b"BESTAETIGT")
    plan = _plan_with_tmp(out, overwrite=True,
                          overwrite_identity=media.file_identity(out))
    media._rename_noreplace = swap_then_rename(b"UNBEKANNT-RACE")
    try:
        actual = plan.commit()
    finally:
        media._rename_noreplace = real_rename
    assert _read(out) == b"UNBEKANNT-RACE", "Race-Datei nicht zurückgestellt"
    assert actual == out.replace(".mp4", "_2.mp4") and _read(actual) == b"EXPORT", actual
    assert plan.backup is None, plan.backup

    # Rückstellung blockiert: dritte Datei erscheint am Zielpfad,
    # unbekannte Race-Datei bleibt als Sicherung erhalten, nichts gelöscht
    out = fresh("feat_commit_race_blocked.mp4")
    _write(out, b"BESTAETIGT")
    plan = _plan_with_tmp(out, overwrite=True,
                          overwrite_identity=media.file_identity(out))
    calls = []

    def swap_and_block(src, dst):
        calls.append((src, dst))
        if len(calls) == 1:  # in die Sicherung: vorher unbekannte Datei unterschieben
            staging = src + ".race-staging"
            _write(staging, b"UNBEKANNT-RACE")
            os.replace(staging, src)
        elif len(calls) == 2:  # Rückstellung: Zielpfad inzwischen wieder belegt
            _write(dst, b"DRITTE-DATEI")
        return real_rename(src, dst)

    media._rename_noreplace = swap_and_block
    try:
        actual = plan.commit()
    finally:
        media._rename_noreplace = real_rename
    assert _read(out) == b"DRITTE-DATEI", "dritte Datei überschrieben"
    assert plan.backup and _read(plan.backup) == b"UNBEKANNT-RACE", plan.backup
    assert actual == out.replace(".mp4", "_2.mp4") and _read(actual) == b"EXPORT", actual
    return "Race-Datei zurückgestellt; bei blockierter Rückstellung als Sicherung erhalten"


check("commit_race_fenster", test_commit_race_window)


def test_commit_unsupported_fs():
    """Dateisystem ohne No-Clobber-Rename und ohne Hardlinks: sauberer
    Abbruch mit OSError statt O_EXCL-Kopie (deren Fehler-Cleanup nur
    per Check-then-Delete ginge und eine ausgetauschte fremde Datei
    löschen könnte). Vorhandene Datei bleibt unangetastet, es entsteht
    keine Kopie/Nummerierung, die Temp-Datei bleibt für cleanup()
    registriert."""
    import errno as errno_mod
    real_rename, real_link = media._rename_noreplace, os.link

    def no_rename(src, dst):
        raise OSError(errno_mod.ENOSYS, "simuliert: kein renameat2")

    def no_link(src, dst):
        raise OSError(errno_mod.EPERM, "simuliert: keine Hardlinks")

    # Bestätigtes Überschreiben, aber keine Sicherung möglich
    out = fresh("feat_commit_unsupported.mp4")
    _write(out, b"ALT")
    plan = _plan_with_tmp(out, b"NEU", overwrite=True,
                          overwrite_identity=media.file_identity(out))
    tmp = plan._tmp
    media._rename_noreplace, os.link = no_rename, no_link
    try:
        try:
            plan.commit()
            raise AssertionError("commit hätte OSError werfen müssen")
        except OSError as e:
            assert "nicht sicher ohne Überschreiben" in str(e), e
    finally:
        media._rename_noreplace, os.link = real_rename, real_link
    assert _read(out) == b"ALT", "Ziel trotz fehlender Sicherung überschrieben/gelöscht"
    assert not os.path.exists(out.replace(".mp4", "_2.mp4")), "Kopie/Nummerierung angelegt"
    assert plan.backup is None
    assert plan._tmp == tmp and os.path.exists(tmp), "Temp nicht für cleanup registriert"
    plan.cleanup()
    assert not os.path.exists(tmp), "cleanup hat Temp-Datei nicht entfernt"
    # Freier Zielpfad: ebenfalls Abbruch, keine Datei angelegt
    out2 = fresh("feat_commit_unsupported_frei.mp4")
    plan = _plan_with_tmp(out2, b"NEU")
    tmp = plan._tmp
    media._rename_noreplace, os.link = no_rename, no_link
    try:
        try:
            plan.commit()
            raise AssertionError("commit hätte OSError werfen müssen")
        except OSError:
            pass
    finally:
        media._rename_noreplace, os.link = real_rename, real_link
    assert not os.path.exists(out2), "trotz Abbruch Datei am Ziel angelegt"
    assert plan._tmp == tmp and os.path.exists(tmp)
    plan.cleanup()
    assert not os.path.exists(tmp)
    return "ohne No-Clobber-Rename/Hardlinks: OSError-Abbruch, Ziel intakt, keine Kopie"


check("commit_unsupported_fs", test_commit_unsupported_fs)


def test_commit_link_temp_leftover():
    """Erfolgreicher Hardlink, aber das Entfernen der Temp-Datei schlägt
    fehl: Der eigene Temp-Rest bleibt für cleanup() registriert
    (plan._tmp), statt vergessen zu werden – auf dem nummerierten Weg
    wie auf dem bestätigten Überschreib-Weg mit Sicherung."""
    import errno as errno_mod
    real_rename, real_remove = media._rename_noreplace, os.remove

    def no_rename(src, dst):
        raise OSError(errno_mod.ENOSYS, "simuliert: kein renameat2")

    def remove_except(tmp):
        def wrapper(path, *args, **kw):
            if path == tmp:
                raise PermissionError("simuliert: Temp-Rest nicht entfernbar")
            return real_remove(path, *args, **kw)
        return wrapper

    # Freier Zielpfad, Platzierung per Hardlink
    out = fresh("feat_commit_link_rest.mp4")
    plan = _plan_with_tmp(out, b"NEU")
    tmp = plan._tmp
    media._rename_noreplace, os.remove = no_rename, remove_except(tmp)
    try:
        actual = plan.commit()
    finally:
        media._rename_noreplace, os.remove = real_rename, real_remove
    assert actual == out and _read(out) == b"NEU", actual
    assert plan._tmp == tmp and os.path.exists(tmp), "Temp-Rest nicht registriert"
    plan.cleanup()
    assert not os.path.exists(tmp) and _read(out) == b"NEU"
    # Bestätigtes Überschreiben: Sicherung per Rename, Platzierung per
    # Hardlink (Rename nur für die Temp-Datei verweigert)
    out = fresh("feat_commit_link_rest_overwrite.mp4")
    _write(out, b"ALT")
    plan = _plan_with_tmp(out, b"NEUER", overwrite=True,
                          overwrite_identity=media.file_identity(out))
    tmp = plan._tmp

    def rename_except_tmp(src, dst):
        if src == tmp:
            raise OSError(errno_mod.ENOSYS, "simuliert: kein renameat2")
        return real_rename(src, dst)

    media._rename_noreplace, os.remove = rename_except_tmp, remove_except(tmp)
    try:
        actual = plan.commit()
    finally:
        media._rename_noreplace, os.remove = real_rename, real_remove
    assert actual == out and _read(out) == b"NEUER", actual
    assert plan.backup and _read(plan.backup) == b"ALT", plan.backup
    assert plan._tmp == tmp and os.path.exists(tmp), "Temp-Rest nicht registriert"
    plan.cleanup()
    assert not os.path.exists(tmp)
    assert _read(out) == b"NEUER" and _read(plan.backup) == b"ALT"
    return "Hardlink-Temp-Rest bleibt registriert, cleanup entfernt ihn, Ziel/Sicherung intakt"


check("commit_link_temp_rest", test_commit_link_temp_leftover)


def test_batch_commit_race():
    """Batch-Export überschreibt nie: Eine erst nach der Planung am
    Zielpfad angelegte Datei bleibt stehen, das Item weicht aus."""
    out = fresh("feat_batch_race_normalisiert.mp4")
    item = batch.BatchItem(path=os.path.join(TMP, "feat_batch_race.mp4"), out=out,
                           plan=media.Plan(out))
    _write(item.plan._reserve_tmp(), b"BATCH-EXPORT")
    _write(out, b"SPAET-ANGELEGT")  # Race nach der Batch-Planung
    actual = batch.commit(item)
    assert _read(out) == b"SPAET-ANGELEGT", "Batch hat späte Datei überschrieben"
    assert actual == out.replace(".mp4", "_2.mp4") and _read(actual) == b"BATCH-EXPORT", actual
    assert item.out == actual
    return "späte Datei am Batch-Ziel intakt, Item wich nummeriert aus"


check("batch_commit_race", test_batch_commit_race)


def test_commit_failure_cleanup():
    """Platzierung schlägt fehl: Temp bleibt registriert, cleanup räumt
    ab, die verdrängte Datei bleibt als Sicherung erhalten."""
    out = fresh("feat_commit_fail.mp4")
    _write(out, b"ALT")
    plan = _plan_with_tmp(out, b"NEU", overwrite=True,
                          overwrite_identity=media.file_identity(out))
    tmp = plan._tmp
    real_place = media._place_noreplace

    def denied(src, dst):
        raise PermissionError("simuliert")

    media._place_noreplace = denied
    try:
        try:
            plan.commit()
            raise AssertionError("commit hätte PermissionError werfen müssen")
        except PermissionError:
            pass
    finally:
        media._place_noreplace = real_place
    assert os.path.exists(tmp), "Temp-Datei schon weg"
    assert plan.backup and _read(plan.backup) == b"ALT", plan.backup
    plan.cleanup()
    assert not os.path.exists(tmp), "cleanup hat Temp-Datei nicht entfernt"
    assert _read(plan.backup) == b"ALT", "cleanup hat Sicherung entfernt"
    return "Platzierungs-PermissionError -> cleanup entfernt Temp, Sicherung erhalten"


check("commit_fehler_cleanup", test_commit_failure_cleanup)


print("\nFehler:", fails)
sys.exit(1 if fails else 0)
