"""ffprobe/ffmpeg-Hilfen und Exportplanung."""
import bisect
import ctypes
import errno
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from typing import Optional

NO_WIN = 0x08000000 if os.name == "nt" else 0
PAD = 0.3  # Sicherheitsrand in Sekunden vor/nach jeder Einblendung


def _find(name):
    exe = name + (".exe" if os.name == "nt" else "")
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        for d in (base, os.path.join(base, "ffmpeg"), os.path.join(base, "ffmpeg", "bin")):
            p = os.path.join(d, exe)
            if os.path.isfile(p):
                return p
    return shutil.which(name)


FFMPEG = _find("ffmpeg")
FFPROBE = _find("ffprobe")


def run(args):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=NO_WIN)


@dataclass
class Mark:
    id: int
    kind: str  # region | cut | intro | outro | crop
    start: float
    end: Optional[float] = None
    rect: Optional[list] = None  # x, y, w, h in Player-Koordinaten (native Videogröße)
    name: str = ""
    method: Optional[str] = None  # nur Einblendungen: delogo | blur | box (None = Standard)


KIND_LABEL = {"region": "Einblendung", "cut": "Schnitt", "intro": "Intro", "outro": "Outro", "crop": "Zuschnitt"}
METHODS = [("delogo", "Retusche"), ("blur", "Unschärfe"), ("box", "Schwarz")]
BUILTIN = {k for k, _ in METHODS}
METHOD_TIP = {"delogo": "Aus der Umgebung auffüllen", "blur": "Unscharf machen", "box": "Schwarz abdecken"}
CODEC_NAME = {"h264": "H.264", "hevc": "H.265", "vp9": "VP9", "vp8": "VP8", "av1": "AV1", "mpeg4": "MPEG-4",
              "mpeg2video": "MPEG-2", "prores": "ProRes", "mjpeg": "MJPEG", "wmv2": "WMV"}


def fmt_time(s, ms=False):
    if s is None:
        return "…"
    s = max(0.0, s)
    h, m, sec = int(s // 3600), int(s % 3600 // 60), s % 60
    if ms:
        sec_s = f"{sec:06.3f}"
    else:
        sec_s = f"{sec:04.1f}"
    return f"{h}:{m:02d}:{sec_s}" if h else f"{m:02d}:{sec_s}"


def parse_time(text):
    t = text.strip().replace(",", ".")
    if not t:
        return None
    try:
        parts = [float(p) for p in t.split(":")]
    except ValueError:
        return None
    if len(parts) > 3 or any(p < 0 for p in parts):
        return None
    v = 0.0
    for p in parts:
        v = v * 60 + p
    return v


_ENCODERS = None


def encoders():
    global _ENCODERS
    if _ENCODERS is None:
        out = run([FFMPEG, "-hide_banner", "-encoders"]).stdout
        _ENCODERS = set(re.findall(r"^\s[VAS][A-Z.]{5}\s+(\S+)", out, re.M))
    return _ENCODERS


def _int(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return 0


def _tag_bps(stream):
    for k, v in (stream.get("tags") or {}).items():
        if k.upper().startswith("BPS"):
            return _int(v)
    return 0


def probe(path):
    r = run([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", path])
    d = json.loads(r.stdout or "{}")
    streams = d.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v:
        raise ValueError("Keine Videospur gefunden.")
    fmt = d.get("format", {})
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if "rotate" in (v.get("tags") or {}):
        rot = int(v["tags"]["rotate"])
    if abs(rot) % 180 == 90:
        w, h = h, w
    fps = 25.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            num, den = v.get(key, "0/0").split("/")
            f = float(num) / float(den)
            if 1 <= f <= 240:
                fps = f
                break
        except (ValueError, ZeroDivisionError):
            pass
    dur = float(fmt.get("duration") or v.get("duration") or 0)
    if dur <= 0:
        raise ValueError("Die Videolänge kann nicht ermittelt werden.")
    abr = (_int(a.get("bit_rate")) or _tag_bps(a) or 128_000) if a else 0
    vbr = _int(v.get("bit_rate")) or _tag_bps(v)
    if not vbr:
        total = _int(fmt.get("bit_rate")) or int(os.path.getsize(path) * 8 / dur)
        vbr = max(300_000, total - abr - 20_000)
    return {
        "w": w, "h": h, "fps": fps, "dur": dur, "start": float(fmt.get("start_time") or 0),
        "ext": os.path.splitext(path)[1].lower(),
        "vcodec": v.get("codec_name", ""), "profile": v.get("profile", ""), "pix_fmt": v.get("pix_fmt", ""),
        "vbitrate": vbr, "vtag": v.get("codec_tag_string", ""),
        "colors": {k: v.get(k) for k in ("color_primaries", "color_transfer", "color_space", "color_range")},
        "audio": a is not None,
        "acodec": a.get("codec_name", "") if a else "", "abitrate": abr,
        "asr": _int(a.get("sample_rate")) if a else 0, "ach": _int(a.get("channels")) if a else 0,
        "alayout": (a.get("channel_layout") or "") if a else "",
        "adur": float(a.get("duration") or 0) if a else 0.0,
    }


def keyframes(path, start=0.0):
    r = run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
             "-of", "csv=p=0", path])
    kf = []
    for line in r.stdout.splitlines():
        p = line.split(",")
        if len(p) >= 2 and "K" in p[1] and p[0] not in ("", "N/A"):
            try:
                kf.append(float(p[0]) - start)
            except ValueError:
                pass
    return sorted(kf)


# --------------------------------------------------------------------------- Intervalle

def removed_intervals(marks, dur):
    iv = []
    for m in marks:
        if m.kind in ("intro", "outro", "cut"):
            e = m.end if m.end is not None else dur
            s, e = max(0.0, min(m.start, e)), min(dur, max(m.start, e))
            if e - s > 0.01:
                iv.append([s, e])
    iv.sort()
    merged = []
    for s, e in iv:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return merged


def keep_intervals(marks, dur):
    keep, t = [], 0.0
    for s, e in removed_intervals(marks, dur):
        if s - t > 0.04:
            keep.append((t, s))
        t = e
    if dur - t > 0.04:
        keep.append((t, dur))
    return keep


def snap_keep(keep, kfs):
    """Segmentanfänge auf den nächstgelegenen Keyframe legen (für verlustfreies Kopieren)."""
    out, dev = [], 0.0
    for a, b in keep:
        if a > 0.001 and kfs:
            i = bisect.bisect_left(kfs, a)
            cands = [kfs[j] for j in (i - 1, i) if 0 <= j < len(kfs) and kfs[j] < b - 0.05]
            if not cands:
                continue
            a2 = min(cands, key=lambda k: abs(k - a))
            dev = max(dev, abs(a2 - a))
            a = a2
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out, dev


# --------------------------------------------------------------------------- Filter

def to_pixels(rect, info, scale, min_size=4, border=2):
    W, H = info["w"], info["h"]
    sx, sy = scale
    x, y, w, h = rect
    x1, y1 = int(round(x * sx)), int(round(y * sy))
    x2, y2 = int(round((x + w) * sx)), int(round((y + h) * sy))
    x1, y1 = max(border, x1) & ~1, max(border, y1) & ~1
    x2, y2 = min(W - border, x2), min(H - border, y2)
    w, h = max(min_size, x2 - x1) & ~1, max(min_size, y2 - y1) & ~1
    x1, y1 = min(x1, W - border - w) & ~1, min(y1, H - border - h) & ~1
    return x1, y1, w, h


def crop_pixels(mark, info, scale):
    x, y, w, h = to_pixels(mark.rect, info, scale, min_size=16, border=0)
    return x, y, w, h


def active_crop(marks, info, scale):
    m = next((m for m in marks if m.kind == "crop" and m.rect), None)
    if not m:
        return None
    c = crop_pixels(m, info, scale)
    return None if (c[2], c[3]) == (info["w"] & ~1, info["h"] & ~1) and c[:2] == (0, 0) else c


def video_filters(label, info, marks, method, scale, offset=0.0, length=None, ai=None):
    """ai: {mark_id: (eingangsindex, t0, x, y)} für Einblendungen, die ein Plugin vorab berechnet hat."""
    dur, parts, ai = info["dur"], [], ai or {}
    for i, m in enumerate(m for m in marks if m.kind == "region" and m.rect):
        s = max(0.0, m.start - PAD) - offset
        e = min(dur, (m.end if m.end is not None else dur) + PAD) - offset
        if e < 0 or (length is not None and s > length):
            continue
        x, y, w, h = to_pixels(m.rect, info, scale)
        en = f"enable='between(t,{max(0.0, s):.3f},{e:.3f})'"
        how = m.method or method
        if how not in BUILTIN:
            if m.id not in ai:
                raise ValueError(f"Die Entfernungsart „{how}“ ist nicht verfügbar – Plugin installieren und "
                                 f"aktivieren oder bei der Einblendung eine andere Art wählen.")
            idx, t0, ax, ay = ai[m.id]
            parts.append(f"[{idx}:v]setpts=PTS-STARTPTS+({t0 - offset:.6f})/TB[ai{i}];"
                         f"[{label}][ai{i}]overlay={ax}:{ay}:eof_action=pass:{en}[r{i}]")
        elif how == "blur":
            r = max(1, min(30, min(w, h) // 4 - 1))
            parts.append(f"[{label}]split[ra{i}][rb{i}];[rb{i}]crop={w}:{h}:{x}:{y},boxblur={r}:2[rk{i}];"
                         f"[ra{i}][rk{i}]overlay={x}:{y}:{en}[r{i}]")
        elif how == "box":
            parts.append(f"[{label}]drawbox=x={x}:y={y}:w={w}:h={h}:color=black:t=fill:{en}[r{i}]")
        else:
            parts.append(f"[{label}]delogo=x={x}:y={y}:w={w}:h={h}:{en}[r{i}]")
        label = f"r{i}"
    c = active_crop(marks, info, scale)
    if c:
        parts.append(f"[{label}]crop={c[2]}:{c[3]}:{c[0]}:{c[1]}[crp]")
        label = "crp"
    return parts, label


def _trim_concat(label, keep, video):
    k = "v" if video else "a"
    trim, setpts = ("trim", "setpts") if video else ("atrim", "asetpts")
    if len(keep) == 1:
        a, b = keep[0]
        return [f"[{label}]{trim}=start={a:.3f}:end={b:.3f},{setpts}=PTS-STARTPTS[{k}cut]"], f"{k}cut"
    n = len(keep)
    parts = [f"[{label}]{'split' if video else 'asplit'}={n}" + "".join(f"[{k}s{i}]" for i in range(n))]
    for i, (a, b) in enumerate(keep):
        parts.append(f"[{k}s{i}]{trim}=start={a:.3f}:end={b:.3f},{setpts}=PTS-STARTPTS[{k}t{i}]")
    parts.append("".join(f"[{k}t{i}]" for i in range(n)) + f"concat=n={n}:v={int(video)}:a={int(not video)}[{k}cut]")
    return parts, f"{k}cut"


# --------------------------------------------------------------------------- Encoder (wie Original)

VENC = {"h264": "libx264", "hevc": "libx265", "vp9": "libvpx-vp9", "vp8": "libvpx", "av1": "libsvtav1",
        "mpeg4": "mpeg4", "mpeg2video": "mpeg2video", "mpeg1video": "mpeg1video", "prores": "prores_ks",
        "mjpeg": "mjpeg", "wmv2": "wmv2", "msmpeg4v3": "msmpeg4"}
AENC = {"aac": "aac", "mp3": "libmp3lame", "opus": "libopus", "vorbis": "libvorbis", "ac3": "ac3", "eac3": "eac3",
        "flac": "flac", "alac": "alac", "pcm_s16le": "pcm_s16le", "pcm_s24le": "pcm_s24le", "wmav2": "wmav2",
        "mp2": "mp2"}
LOSSLESS_A = {"flac", "alac", "pcm_s16le", "pcm_s24le"}


def video_encoder(info):
    enc = VENC.get(info["vcodec"])
    return enc if enc in encoders() else "libx264"


def video_encode_args(info, gop=None):
    enc = video_encoder(info)
    br = info["vbitrate"]
    a = ["-c:v", enc]
    if enc in ("libx264", "libx265"):
        a += ["-preset", "medium"]
    elif enc in ("libvpx-vp9", "libvpx"):
        a += ["-deadline", "good", "-cpu-used", "2", "-row-mt", "1"]
    elif enc == "libsvtav1":
        a += ["-preset", "8"]
    if enc == "prores_ks":
        pass
    elif br:
        a += ["-b:v", str(br)]
        if enc in ("libx264", "libx265", "libvpx-vp9", "libvpx", "mpeg4", "mpeg2video"):
            a += ["-maxrate", str(int(br * 1.5)), "-bufsize", str(br * 2)]
    prof = (info.get("profile") or "").lower()
    if enc == "libx264" and prof in ("baseline", "constrained baseline", "main", "high"):
        a += ["-profile:v", "baseline" if "baseline" in prof else prof]
    if enc == "libx265" and prof in ("main", "main 10"):
        a += ["-profile:v", prof.replace(" ", "")]
    if info.get("pix_fmt") and info["vcodec"] in VENC:
        a += ["-pix_fmt", info["pix_fmt"]]
    if gop and enc not in ("prores_ks", "mjpeg"):
        a += ["-g", str(gop)]
    c = info.get("colors") or {}
    for opt, key in (("-color_primaries", "color_primaries"), ("-color_trc", "color_transfer"),
                     ("-colorspace", "color_space"), ("-color_range", "color_range")):
        if c.get(key) and c[key] not in ("unknown", "reserved"):
            a += [opt, c[key]]
    if enc == "libx265" and info["ext"] in (".mp4", ".m4v", ".mov"):
        a += ["-tag:v", "hvc1"]
    return a


def audio_encoder(info):
    enc = AENC.get(info["acodec"])
    return enc if enc in encoders() else "aac"


def audio_encode_args(info):
    enc = audio_encoder(info)
    a = ["-c:a", enc]
    if info["acodec"] not in LOSSLESS_A and info["abitrate"]:
        a += ["-b:a", str(info["abitrate"])]
    if info["ach"]:
        a += ["-ac", str(info["ach"])]
    return a


def out_sample_rate(info):
    if audio_encoder(info) == "libopus":
        return 48000
    return info["asr"] or 48000


def gop_from_keyframes(kfs, fps):
    if len(kfs) < 3:
        return None
    gaps = sorted(b - a for a, b in zip(kfs, kfs[1:]) if b > a)
    g = int(round(gaps[len(gaps) // 2] * fps))
    return g if 1 <= g <= 1000 else None


def loudnorm(target, meas=None, json_out=False):
    f = f"loudnorm=I={target}:TP=-1.5:LRA=11"
    if json_out:
        f += ":print_format=json"
    if meas:
        f += (f":measured_I={meas['input_i']}:measured_TP={meas['input_tp']}:measured_LRA={meas['input_lra']}"
              f":measured_thresh={meas['input_thresh']}:offset={meas['target_offset']}:linear=true")
    return f


def parse_loudnorm(stderr):
    m = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr, re.S)
    if not m:
        return None
    try:
        d = json.loads(m[-1])
    except json.JSONDecodeError:
        return None
    keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if not all(k in d for k in keys):
        return None
    try:
        if any(abs(float(d[k])) == float("inf") for k in keys):
            return None
    except ValueError:
        return None
    return d


# --------------------------------------------------------------------------- Exportplan

def file_identity(path):
    """Identität einer vorhandenen regulären Datei (Gerät, Inode, Größe,
    mtime) oder None. Damit lässt sich prüfen, ob am Zielpfad noch genau
    die Datei liegt, deren Überschreiben der Nutzer bestätigt hat – eine
    erst danach angelegte oder ersetzte Datei hat eine andere Identität.
    Allein die Prüfung vor einem os.replace wäre aber ein TOCTOU-Fenster;
    commit() sichert die tatsächlich verdrängte Datei deshalb erst per
    No-Clobber-Verschiebung und verifiziert ihre Identität an der
    Sicherung, statt sich auf die Vorab-Prüfung zu verlassen."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def _rename_noreplace(src, dst):
    """src atomar nach dst verschieben, ohne eine vorhandene Datei zu
    ersetzen – auch nicht eine, die erst im selben Moment an dst
    auftaucht. FileExistsError, wenn dst existiert; OSError (z. B.
    ENOSYS/EINVAL), wenn Plattform/Dateisystem das nicht kann. Aufrufer
    müssen dann fail-closed ausweichen statt zu ersetzen."""
    if os.name == "nt":
        os.rename(src, dst)  # Windows: schlägt fehl statt zu ersetzen
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith("linux"):
        # renameat2(AT_FDCWD, src, AT_FDCWD, dst, RENAME_NOREPLACE)
        nr = {"x86_64": 316, "aarch64": 276, "i386": 353, "armv7l": 382}.get(os.uname().machine)
        if nr is None:
            raise OSError(errno.ENOSYS, "renameat2 auf dieser Architektur unbekannt", src, dst)
        ret = libc.syscall(nr, -100, os.fsencode(src), -100, os.fsencode(dst), 1)
    elif sys.platform == "darwin":
        ret = libc.renamex_np(os.fsencode(src), os.fsencode(dst), 0x00000004)  # RENAME_EXCL
    else:
        raise OSError(errno.ENOSYS, "No-Clobber-Rename auf dieser Plattform unbekannt", src, dst)
    if ret != 0:
        err = ctypes.get_errno()
        if err == errno.EEXIST:
            raise FileExistsError(err, os.strerror(err), src, dst)
        raise OSError(err, os.strerror(err), src, dst)


def _place_noreplace(tmp, cand):
    """Eigene Temp-Datei ohne Überschreiben an cand bringen.
    FileExistsError, wenn cand (inzwischen) existiert; andere OSError
    lassen tmp registriert, damit cleanup() sie entfernen kann.
    Liefert True, wenn tmp verbraucht/entfernt ist, und False, wenn
    nach erfolgreichem Hardlink ein eigener Temp-Rest übrig bleibt –
    der Aufrufer muss tmp dann für cleanup() registriert lassen.
    Geht weder No-Clobber-Rename noch Hardlink, wird sauber mit
    OSError abgebrochen statt per Kopie zu platzieren: Eine Kopie in
    eine exklusiv angelegte Datei ließe sich im Fehlerfall nur per
    Check-then-Delete aufräumen, was eine im Race-Fenster
    ausgetauschte fremde Datei löschen könnte (fail-closed)."""
    try:
        _rename_noreplace(tmp, cand)
        return True
    except FileExistsError:
        raise
    except OSError:
        pass  # Dateisystem ohne No-Clobber-Rename (z. B. exFAT): Hardlink versuchen
    try:
        os.link(tmp, cand)  # atomar, schlägt fehl statt zu überschreiben
    except FileExistsError:
        raise
    except OSError as e:
        raise OSError(
            e.errno or errno.EPERM,
            "Die Datei kann auf diesem Dateisystem nicht sicher ohne "
            "Überschreiben angelegt werden (weder No-Clobber-Rename noch "
            "Hardlink möglich); der Export wurde abgebrochen, vorhandene "
            "Dateien bleiben unangetastet",
            cand,
        ) from e
    try:
        os.remove(tmp)
        return True
    except OSError:
        return False  # Ziel steht; Temp-Rest bleibt für cleanup() registriert


class Plan:
    """Exportplan. ffmpeg schreibt immer in eine exklusiv reservierte
    Temp-Datei im Zielordner; erst commit() bringt sie auf den Zielpfad.
    Ohne bestätigtes Überschreiben weicht commit() einer vorhandenen
    Datei nummeriert aus und überschreibt nie etwas.

    Bestätigtes Überschreiben (overwrite=True mit overwrite_identity =
    Identität genau der bestätigten Datei) läuft mit abgesicherter
    Sicherung: Die Datei am Zielpfad wird per No-Clobber-Rename in eine
    eindeutige Sicherung (name_sicherung.ext, ggf. nummeriert)
    verschoben und ihre Identität dort verifiziert. Stimmt sie, kommt
    der Export No-Clobber an den Zielpfad und die Sicherung bleibt
    erhalten (self.backup). Stimmt sie nicht – die bestätigte Datei
    wurde im Race-Fenster durch eine unbekannte ersetzt –, wird die
    unbekannte Datei verifiziert an den Zielpfad zurückgestellt (oder,
    falls dort inzwischen wieder etwas liegt, als Sicherung erhalten)
    und der Export weicht nummeriert aus. Eine unbekannte Datei wird
    nie gelöscht. Kann das Dateisystem kein No-Clobber-Rename oder ist
    die Zieldatei gesperrt, bleibt sie unangetastet und der Export
    weicht nummeriert aus; geht auch kein Hardlink, bricht commit()
    mit OSError ab statt zu kopieren (fail-closed). overwrite=True ohne Identität
    bestätigt keine konkrete Datei und überschreibt deshalb nichts."""

    def __init__(self, out="", overwrite=False, overwrite_identity=None):
        self.analysis = None   # ffmpeg-Argumente der Lautheitsmessung oder None
        self.final = None      # fn(messwerte) -> ffmpeg-Argumente (schreibt in die Temp-Datei)
        self.total = 0.0       # Dauer des Ergebnisses
        self.summary = ""
        self.reencode = False
        self.mode = ""         # kurze Beschreibung für die Ergebnis-Übersicht
        self.note = ""         # Hinweis zur Schnittgenauigkeit
        self.size = 0          # geschätzte Dateigröße in Byte
        self.out = out         # gewünschter Zielpfad; nach commit() der tatsächliche
        self.overwrite = overwrite
        self.overwrite_identity = overwrite_identity
        self.backup = None     # Sicherung der verdrängten Datei, falls angelegt
        self._tmp = None       # Temp-Datei des laufenden final()-Laufs

    def _reserve_tmp(self):
        """Exklusive Temp-Datei im Zielordner anlegen (ffmpeg überschreibt
        nur diese eigene Datei) und ihren Pfad liefern."""
        self.cleanup()
        directory = os.path.dirname(os.path.abspath(self.out))
        base, ext = os.path.splitext(os.path.basename(self.out))
        fd, self._tmp = tempfile.mkstemp(prefix=f".{base[:60]}.videoputzer-", suffix=ext, dir=directory)
        os.close(fd)
        return self._tmp

    def _move_to_backup(self):
        """Datei am Zielpfad No-Clobber in eine eindeutige Sicherung
        verschieben und deren Pfad liefern. None, wenn das nicht sicher
        geht (Datei weg, gesperrt, Dateisystem ohne No-Clobber-Rename) –
        dann bleibt der Zielpfad unangetastet."""
        base, ext = os.path.splitext(self.out)
        for n in range(1, 1000):
            cand = f"{base}_sicherung{ext}" if n == 1 else f"{base}_sicherung_{n}{ext}"
            try:
                _rename_noreplace(self.out, cand)
                return cand
            except FileExistsError:
                continue  # Sicherungsname belegt: nächsten nehmen
            except OSError:
                return None
        return None

    def commit(self):
        """Fertige Temp-Datei an den Zielpfad bringen (siehe Klassen-
        Docstring). Liefert den tatsächlichen Zielpfad (ggf. nummeriert
        ausgewichen); self.backup nennt eine erhaltene Sicherung.
        Schlägt das Commit fehl, bleibt die Temp-Datei registriert,
        damit cleanup() sie noch entfernen kann."""
        if not self._tmp:
            return self.out
        tmp = self._tmp
        # Vorab-Prüfung nur für den Normalfall (schon ersetzte Datei gar
        # erst nicht anfassen); die Sicherheit kommt aus Sicherung +
        # Verifikation unten, nicht aus dieser Prüfung.
        if (self.overwrite and self.overwrite_identity is not None
                and file_identity(self.out) == self.overwrite_identity):
            backup = self._move_to_backup()
            if backup is not None:
                if file_identity(backup) == self.overwrite_identity:
                    # Genau die bestätigte Datei verdrängt; Sicherung bleibt.
                    self.backup = backup
                    try:
                        placed = _place_noreplace(tmp, self.out)
                    except FileExistsError:
                        pass  # neue unbekannte Datei am Ziel: unten nummeriert ausweichen
                    except OSError:
                        pass  # Sicherung erhalten; unten nummeriert versuchen / Fehler melden
                    else:
                        if placed:
                            self._tmp = None
                        # sonst: eigener Temp-Rest bleibt für cleanup() registriert
                        return self.out
                else:
                    # Unbekannte Datei im Race-Fenster verdrängt: verifiziert
                    # zurückstellen, sonst als Sicherung erhalten – nie löschen.
                    try:
                        _rename_noreplace(backup, self.out)
                    except OSError:
                        self.backup = backup
        # Kein (mehr) bestätigtes Überschreiben: vorhandener Datei ausweichen.
        base, ext = os.path.splitext(self.out)
        cand, n = self.out, 2
        while True:
            try:
                placed = _place_noreplace(tmp, cand)
            except FileExistsError:
                cand = f"{base}_{n}{ext}"
                n += 1
                continue
            if placed:
                self._tmp = None
            # sonst: eigener Temp-Rest bleibt für cleanup() registriert
            self.out = cand
            return cand

    def cleanup(self):
        """Temp-Datei eines abgebrochenen/fehlgeschlagenen Laufs entfernen.
        Eine angelegte Sicherung bleibt bewusst erhalten."""
        if self._tmp:
            try:
                os.remove(self._tmp)
            except OSError:
                pass
            self._tmp = None


def _concat_list(path, segs, start, listfile):
    esc = path.replace("\\", "/").replace("'", "'\\''")
    lines = ["ffconcat version 1.0"]
    for a, b in segs:
        lines += [f"file '{esc}'", f"inpoint {a + start:.6f}", f"outpoint {b + start:.6f}"]
    with open(listfile, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _ai_inputs(clips, first):
    args, ai = [], {}
    for n, c in enumerate(clips or []):
        args += ["-i", c.path]
        ai[c.mark_id] = (first + n, c.t0, c.x, c.y)
    return args, ai


def _insert_segments(keep, inserts):
    """Segmentfolge Hauptvideo/Bibliotheks-Clips (siehe vp.library.build_timeline)."""
    from .library import build_timeline
    return build_timeline(keep, inserts)


# Gemeinsames Segment-Format: unterstützte Formate des Hauptvideos bleiben
# erhalten (inkl. 10/12 Bit), alles andere wird auf yuv420p normalisiert.
SEGMENT_PIX_FMTS = {"yuv420p", "yuv422p", "yuv444p", "nv12",
                    "yuv420p10le", "yuv422p10le", "yuv444p10le",
                    "yuv420p12le", "yuv422p12le", "yuv444p12le",
                    "p010le", "p012le"}
_LAYOUT_BY_CHANNELS = {1: "mono", 2: "stereo", 3: "2.1", 4: "4.0", 5: "5.0",
                       6: "5.1", 7: "6.1", 8: "7.1"}


def audio_layout(info):
    """Kanal-Layout des Hauptvideos (z. B. „5.1(side)“) für Filtergraphen;
    Fallback über die Kanalzahl, wenn ffprobe kein Layout liefert."""
    layout = info.get("alayout") or ""
    if layout and re.fullmatch(r"[0-9a-zA-Z.()]+", layout):
        return layout
    return _LAYOUT_BY_CHANNELS.get(info.get("ach") or 2, "stereo")


def _segment_graph(info, marks, scale, segments, vlabel, insert_index, with_video=True):
    """Filtergraph für die Segmentfolge: Clips auf Format/FPS des Hauptvideos
    normalisieren (scale/pad/fps) und alles per concat aneinanderhängen.
    insert_index: id(Insert) -> ffmpeg-Eingangsindex. Liefert (vparts, vlabel, aparts, alabel)."""
    crop = active_crop(marks, info, scale)
    tw, th = (crop[2], crop[3]) if crop else (info["w"] & ~1, info["h"] & ~1)
    fps = info["fps"]
    pix = info["pix_fmt"] if info["pix_fmt"] in SEGMENT_PIX_FMTS else "yuv420p"
    sr = out_sample_rate(info)
    layout = audio_layout(info)
    mains = [s for s in segments if s[0] == "main"]
    vparts, aparts, vlabels, alabels = [], [], [], []
    if with_video and len(mains) > 1:
        vparts.append(f"[{vlabel}]split={len(mains)}" + "".join(f"[ms{i}]" for i in range(len(mains))))
    if info["audio"] and len(mains) > 1:
        aparts.append(f"[0:a:0]asplit={len(mains)}" + "".join(f"[as{i}]" for i in range(len(mains))))
    mi = 0
    for n, seg in enumerate(segments):
        if seg[0] == "main":
            _, a, b = seg
            src = f"ms{mi}" if len(mains) > 1 else vlabel
            if with_video:
                vparts.append(f"[{src}]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS,"
                              f"fps={fps:.6f},setsar=1,format={pix}[vseg{n}]")
                vlabels.append(f"vseg{n}")
            if info["audio"]:
                asrc = f"as{mi}" if len(mains) > 1 else "0:a:0"
                aparts.append(f"[{asrc}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,"
                              f"aresample={sr},aformat=sample_fmts=fltp:channel_layouts={layout}[aseg{n}]")
                alabels.append(f"aseg{n}")
            mi += 1
        else:
            ins = seg[1]
            idx = insert_index[id(ins)]
            if with_video:
                vparts.append(
                    f"[{idx}:v:0]trim=start={ins.start:.3f}:end={ins.end:.3f},setpts=PTS-STARTPTS,"
                    f"fps={fps:.6f},scale={tw}:{th}:force_original_aspect_ratio=decrease,"
                    f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2,setsar=1,format={pix}[vseg{n}]")
                vlabels.append(f"vseg{n}")
            if info["audio"]:
                if ins.info["audio"]:
                    # Clip-Ton über eine Stille-Basis in Clip-Länge mischen:
                    # Endet die Tonspur vor dem Insert-Bereich (oder ist ihre
                    # Dauer unbekannt, adur=0 z. B. bei MKV), liefert atrim
                    # keine Frames – apad allein ließe ffmpeg dann mit
                    # „Invalid data“ abbrechen, die Stille-Basis trägt das
                    # Segment. Vorhandener Ton bleibt unverändert erhalten.
                    aparts.append(f"anullsrc=channel_layout={layout}:sample_rate={sr},"
                                  f"atrim=0:{ins.duration:.3f},asetpts=PTS-STARTPTS[sil{n}]")
                    aparts.append(f"[{idx}:a:0]atrim=start={ins.start:.3f}:end={ins.end:.3f},"
                                  f"asetpts=PTS-STARTPTS,aresample={sr},"
                                  f"aformat=sample_fmts=fltp:channel_layouts={layout}[clip{n}]")
                    aparts.append(f"[sil{n}][clip{n}]amix=inputs=2:duration=first"
                                  f":dropout_transition=0:normalize=0,"
                                  f"atrim=0:{ins.duration:.3f},asetpts=PTS-STARTPTS,"
                                  f"aresample={sr},aformat=sample_fmts=fltp:channel_layouts={layout}[aseg{n}]")
                else:  # Clip ohne Ton: Stille in Clip-Länge, damit die Spur durchläuft
                    aparts.append(f"anullsrc=channel_layout={layout}:sample_rate={sr},"
                                  f"atrim=0:{ins.duration:.3f},asetpts=PTS-STARTPTS[aseg{n}]")
                alabels.append(f"aseg{n}")
    if with_video:
        if len(vlabels) == 1:
            vparts.append(f"[{vlabels[0]}]null[vcat]")
        else:
            vparts.append("".join(f"[{v}]" for v in vlabels) + f"concat=n={len(vlabels)}:v=1:a=0[vcat]")
    if info["audio"]:
        if len(alabels) == 1:
            aparts.append(f"[{alabels[0]}]anull[acat]")
        else:
            aparts.append("".join(f"[{a}]" for a in alabels) + f"concat=n={len(alabels)}:v=0:a=1[acat]")
    return vparts, "vcat", aparts, "acat"


def plan_export(path, out, info, marks, method, loud_target, scale, kfs, exact, tmpdir=None, clips=None,
                inserts=None, overwrite=False, overwrite_identity=None):
    """tmpdir=None: nur planen/beschreiben, keine Dateien schreiben. clips: KI-Ausschnitte (plugins.AiClip).
    inserts: Bibliotheks-Clips (library.Insert), die in die Timeline geschnitten werden.
    overwrite=True nur, wenn der Nutzer das Überschreiben von out bestätigt hat
    (mit overwrite_identity = file_identity(out) vor der Bestätigungs-Rückfrage);
    Plan.commit() sichert die verdrängte Datei dann als _sicherung, sonst
    weicht es einer vorhandenen Datei nummeriert aus und überschreibt nichts."""
    dur = info["dur"]
    removed = removed_intervals(marks, dur)
    keep = keep_intervals(marks, dur)
    if not keep:
        raise ValueError("Es würde nichts vom Video übrig bleiben.")
    inserts = [i for i in (inserts or []) if i.at is not None and i.duration > 0.04]
    cutting = bool(removed)
    has_vfx = any(m.kind == "region" and m.rect for m in marks) or active_crop(marks, info, scale) is not None
    has_audio = info["audio"]
    loud = has_audio and loud_target is not None
    if not cutting and not has_vfx and not loud and not inserts:
        raise ValueError("Es ist noch nichts markiert.")
    plan = Plan(out, overwrite=overwrite, overwrite_identity=overwrite_identity)
    plan.reencode = has_vfx or (cutting and exact) or bool(inserts)
    ext = os.path.splitext(out)[1].lower()
    tail = ["-map_metadata", "0"]
    if ext in (".mp4", ".m4v", ".mov"):
        tail += ["-movflags", "+faststart"]
    tail += ["-progress", "pipe:1", "-nostats"]  # Ziel hängt final() als Temp-Datei an
    base = [FFMPEG, "-hide_banner", "-nostdin", "-y"]
    vname = CODEC_NAME.get(info["vcodec"], info["vcodec"].upper())

    if not plan.reencode:
        if cutting:
            if kfs is None:
                raise ValueError("Keyframes werden noch ermittelt …")
            segs, dev = snap_keep(keep, kfs)
            if not segs:
                raise ValueError("Es würde nichts vom Video übrig bleiben.")
            listfile = os.path.join(tmpdir, "schnitt.ffconcat") if tmpdir else None
            if listfile:
                _concat_list(path, segs, info["start"], listfile)
            inp = ["-f", "concat", "-safe", "0", "-i", listfile or "-"]
            plan.total = sum(b - a for a, b in segs)
        else:
            dev = 0.0
            inp = ["-i", path]
            plan.total = dur
        if loud:
            plan.analysis = base + inp + ["-map", "0:a:0", "-af", loudnorm(loud_target, json_out=True),
                                          "-f", "null", "-progress", "pipe:1", "-nostats", "-"]

        def final(meas):
            args = base + inp + ["-map", "0:v:0"] + (["-map", "0:a:0"] if has_audio else []) + ["-c:v", "copy"]
            if has_audio:
                if loud:
                    args += ["-af", f"{loudnorm(loud_target, meas)},aresample={out_sample_rate(info)},"
                                    f"aformat=channel_layouts={audio_layout(info)}"]
                    args += audio_encode_args(info)
                else:
                    args += ["-c:a", "copy"]
            return args + ["-avoid_negative_ts", "make_zero"] + tail + [plan._reserve_tmp()]

        plan.final = final
        s = f"Video ({vname}) wird verlustfrei übernommen."
        plan.mode = "verlustfrei kopiert"
        if cutting and dev > 0.05:
            plan.note = f"auf Keyframes, bis {dev:.1f} s Abweichung".replace(".", ",")
            s += f" Schnitte liegen auf Keyframes (bis {dev:.1f} s Abweichung)".replace(".", ",") + "."
        plan.summary = s
        try:
            plan.size = int(os.path.getsize(path) * plan.total / dur)
        except OSError:
            plan.size = 0
        return plan

    ai_args, ai = _ai_inputs(clips, 1)
    vparts, vlabel = video_filters("0:v:0", info, marks, method, scale, ai=ai)
    ins_args, ins_index = [], {}
    if inserts:
        for n, ins in enumerate(inserts):
            ins_args += ["-i", ins.path]
            ins_index[id(ins)] = 1 + len(clips or []) + n
        segments = _insert_segments(keep, inserts)
        sp, vlabel, aparts, alabel = _segment_graph(info, marks, scale, segments, vlabel, ins_index)
        vparts += sp
        from .library import timeline_duration
        plan.total = timeline_duration(segments)
    else:
        if cutting:
            p, vlabel = _trim_concat(vlabel, keep, True)
            vparts += p
        aparts, alabel = (_trim_concat("0:a:0", keep, False) if has_audio and cutting else ([], "0:a:0"))
        plan.total = sum(b - a for a, b in keep)
    venc = video_encode_args(info, gop_from_keyframes(kfs or [], info["fps"]))
    if loud:
        if inserts:
            # Messung über die fertige Tonspur inkl. Clip-Ton (eigene Eingangsliste)
            a_index = {id(ins): 1 + n for n, ins in enumerate(inserts)}
            _, _, a_aparts, a_alabel = _segment_graph(info, marks, scale, segments, "0:v:0", a_index,
                                                      with_video=False)
            g = ";".join(a_aparts + [f"[{a_alabel}]{loudnorm(loud_target, json_out=True)}[aout]"])
            a_inputs = ["-i", path] + [a for ins in inserts for a in ("-i", ins.path)]
            plan.analysis = base + a_inputs + ["-filter_complex", g, "-map", "[aout]", "-f", "null",
                                               "-progress", "pipe:1", "-nostats", "-"]
        else:
            g = ";".join(aparts + [f"[{alabel}]{loudnorm(loud_target, json_out=True)}[aout]"])
            plan.analysis = base + ["-i", path, "-filter_complex", g, "-map", "[aout]", "-f", "null",
                                    "-progress", "pipe:1", "-nostats", "-"]

    def final(meas):
        ap, al = list(aparts), alabel
        if loud:
            ap.append(f"[{al}]{loudnorm(loud_target, meas)},aresample={out_sample_rate(info)},"
                      f"aformat=channel_layouts={audio_layout(info)}[aout]")
            al = "aout"
        args = base + ["-i", path] + ai_args + ins_args + ["-filter_complex", ";".join(vparts + ap),
                                                           "-map", f"[{vlabel}]"]
        if has_audio:
            args += ["-map", f"[{al}]" if ap else "0:a:0"]
        args += venc
        if has_audio:
            args += audio_encode_args(info) if ap else ["-c:a", "copy"]
        return args + tail + [plan._reserve_tmp()]

    plan.final = final
    br = f"{info['vbitrate'] / 1e6:.1f}".replace(".", ",")
    plan.summary = f"Video wird neu kodiert: {vname}, {br} Mbit/s wie das Original."
    if inserts:
        plan.summary += f" {len(inserts)} Bibliotheks-Clip(s) werden eingefügt und auf Format/Bildrate normalisiert."
    plan.mode = f"neu kodiert ({vname}, {br} Mbit/s)"
    plan.size = int((info["vbitrate"] + (info["abitrate"] if has_audio else 0)) * plan.total / 8 * 1.01)
    return plan


def plan_preview(path, before, after, info, marks, method, scale, a, b, clips=None):
    ai_args, ai = _ai_inputs(clips, 1)
    vparts, vlabel = video_filters("pv", info, marks, method, scale, offset=a, length=b - a, ai=ai)
    if not vparts:
        raise ValueError("Im Vorschaubereich ist keine Einblendung und kein Zuschnitt markiert.")
    graph = ";".join(["[0:v:0]split[ov][pv]"] + vparts)
    enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", "-pix_fmt", "yuv420p"]
    aud = (["-map", "0:a:0", "-c:a", "aac"] if info["audio"] else [])
    return [FFMPEG, "-hide_banner", "-nostdin", "-y", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", path, *ai_args,
            "-filter_complex", graph,
            "-map", "[ov]", *aud, *enc, before,
            "-map", f"[{vlabel}]", *aud, *enc, "-progress", "pipe:1", "-nostats", after]


# --------------------------------------------------------------------------- Analysen für die Oberfläche

def thumb_size(info, height):
    w = max(2, int(round(height * info["w"] / max(1, info["h"]))) & ~1)
    return w, height & ~1


def thumbnails(path, info, count, height, on_frame, stop=lambda: False):
    """Liefert count Vorschaubilder (rgb24-Bytes) gleichmäßig über das Video verteilt.
    Dekodiert nur Keyframes, damit es auch bei langen Videos schnell geht."""
    tw, th = thumb_size(info, height)
    step = info["dur"] / count
    size = tw * th * 3
    args = [FFMPEG, "-v", "error", "-nostdin", "-skip_frame", "nokey", "-i", path, "-an", "-sn", "-dn",
            "-vf", f"fps=1/{step:.6f}:round=near,scale={tw}:{th}:flags=bilinear",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WIN)
    i = 0
    try:
        while i < count and not stop():
            buf = proc.stdout.read(size)
            if not buf or len(buf) < size:
                break
            on_frame(i * step, tw, th, buf)
            i += 1
    finally:
        proc.kill()
        proc.wait()
    return i


def waveform(path, rate=100):
    """Spitzenpegel der ersten Tonspur, rate Werte pro Sekunde, 0..1."""
    import array
    sub = 8
    r = subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-vn", "-ac", "1",
                        "-ar", str(rate * sub), "-f", "s16le", "-"], capture_output=True, creationflags=NO_WIN)
    a = array.array("h")
    a.frombytes(r.stdout[:len(r.stdout) // 2 * 2])
    if sys.byteorder != "little":
        a.byteswap()
    peaks = [max(max(a[i:i + sub]), -min(a[i:i + sub])) for i in range(0, len(a) - sub + 1, sub)]
    if not peaks:
        return []
    top = sorted(peaks)[int(len(peaks) * 0.995)]  # einzelne Knackser nicht als Maßstab nehmen
    if top <= 0:
        return []
    return [min(1.0, p / top) ** 0.7 for p in peaks]


def detect_borders(path, info):
    """Schwarze Ränder an mehreren Stellen messen; liefert das größte gefundene Bild (x, y, w, h) in Pixeln."""
    dur, found = info["dur"], []
    for frac in (0.1, 0.3, 0.5, 0.7, 0.9):
        r = run([FFMPEG, "-hide_banner", "-nostdin", "-ss", f"{dur * frac:.2f}", "-i", path, "-frames:v", "25",
                 "-an", "-vf", "cropdetect=limit=24:round=2:reset=0", "-f", "null", "-"])
        m = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", r.stderr)
        if m:
            w, h, x, y = map(int, m[-1])
            if w > 0 and h > 0:
                found.append((x, y, x + w, y + h))
    if not found:
        return None
    x1, y1 = min(f[0] for f in found), min(f[1] for f in found)
    x2, y2 = max(f[2] for f in found), max(f[3] for f in found)
    x2, y2 = min(info["w"], x2), min(info["h"], y2)
    return x1, y1, x2 - x1, y2 - y1
