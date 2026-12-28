"""Einblendungen/Wasserzeichen ohne KI finden (klassische Bildauswertung).

Verfahren: Das Video wird zeitlich abgetastet (Graustufen, verkleinert).
In gleitenden Zeitfenstern gelten Pixel als Kandidaten, die sich kaum
verändern (niedrige zeitliche Streuung), aber starke Kanten haben
(hoher Gradient im Mittelbild) – typisch für Logos, Banner und
Wasserzeichen über bewegtem Bild. Benachbarte Kandidaten-Zellen werden
zu Rechtecken zusammengefasst und über die Fenster zu Zeitbereichen
verschmolzen.

Bewusst konservativ: In Fenstern ohne ausreichende Bildbewegung wird
nichts gemeldet (eine ruhige Szene ist kein Overlay), und nur
ausreichend große, gut gefüllte Cluster zählen. Lieber ein Treffer
weniger als ein falscher Vorschlag.

Keine neue Abhängigkeit: ffmpeg liefert die Frames, die Auswertung ist
reines Python und ohne GUI testbar (analyze()).
"""
import subprocess
from dataclasses import dataclass
from typing import Optional

from . import media

# Schwellen (Grauwerte 0..255 im verkleinerten Bild)
SAMPLE_RATE = 2.0        # abgetastete Bilder pro Sekunde
SAMPLE_WIDTH = 320       # Breite des Auswertungsbildes
WINDOW_S = 3.0           # Länge eines Zeitfensters in Sekunden
STATIC_STD = 7.0         # max. zeitliche Streuung für „statisch“
EDGE_GRAD = 14.0         # min. Gradient im Mittelbild für „Kante“
MOTION_STD = 12.0        # ab dieser Streuung gilt ein Pixel als bewegt
MOTION_FRACTION = 0.15   # Anteil bewegter Pixel, damit ein Fenster zählt
CELL = 8                 # Rasterzelle in Pixeln (Auswertungsbild)
CELL_MIN_PIXELS = 6      # Kandidaten-Pixel pro Zelle, damit sie aktiv ist
MIN_CELLS_W = 3          # Mindestbreite eines Clusters in Zellen
MIN_CELLS_H = 2          # Mindesthöhe eines Clusters in Zellen
MIN_CELLS = 6            # Mindestfläche eines Clusters in Zellen
MIN_FILL = 0.35          # Mindestfüllung des umschließenden Rechtecks
MIN_DURATION = 1.5       # Mindestdauer eines Kandidaten in Sekunden
MATCH_DIFF = 12.0        # max. mittlere Abweichung zum Template für „vorhanden“


@dataclass
class Candidate:
    rect: list               # x, y, w, h in Pixeln des Originalvideos
    start: float
    end: float
    score: float = 0.0       # 0..1, Füllgrad des Clusters


def sample_frames(path, info, rate=SAMPLE_RATE, width=SAMPLE_WIDTH):
    """Graustufen-Frames (bytes) gleichmäßig über das Video; liefert (frames, w, h)."""
    w = min(width, info["w"]) & ~1
    h = max(2, int(round(w * info["h"] / max(1, info["w"]))) & ~1)
    args = [media.FFMPEG, "-v", "error", "-nostdin", "-i", path, "-an", "-sn", "-dn",
            "-vf", f"fps={rate}:round=near,scale={w}:{h}:flags=bilinear,format=gray",
            "-f", "rawvideo", "-"]
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=media.NO_WIN)
    frames, size = [], w * h
    try:
        while True:
            buf = proc.stdout.read(size)
            if not buf or len(buf) < size:
                break
            frames.append(buf)
    finally:
        proc.kill()
        proc.wait()
    return frames, w, h


def _window_candidates(frames, w, h):
    """Kandidaten-Rechtecke (Zellkoordinaten) eines Zeitfensters."""
    n = len(frames)
    if n < 3:
        return []
    mean = [0.0] * (w * h)
    for f in frames:
        for i, v in enumerate(f):
            mean[i] += v
    mean = [v / n for v in mean]
    var = [0.0] * (w * h)
    for f in frames:
        for i, v in enumerate(f):
            d = v - mean[i]
            var[i] += d * d
    std = [(v / n) ** 0.5 for v in var]
    moving = sum(1 for s in std if s > MOTION_STD)
    if moving < MOTION_FRACTION * w * h:
        return []  # Szene zu ruhig: statisch heißt hier nichts
    gw, gh = w // CELL, h // CELL
    active = [[False] * gw for _ in range(gh)]
    for gy in range(gh):
        for gx in range(gw):
            hits = 0
            for y in range(gy * CELL, (gy + 1) * CELL):
                row = y * w
                for x in range(gx * CELL, (gx + 1) * CELL):
                    i = row + x
                    if std[i] > STATIC_STD:
                        continue
                    grad = 0.0
                    if x + 1 < w:
                        grad = max(grad, abs(mean[i + 1] - mean[i]))
                    if y + 1 < h:
                        grad = max(grad, abs(mean[i + w] - mean[i]))
                    if grad >= EDGE_GRAD:
                        hits += 1
            active[gy][gx] = hits >= CELL_MIN_PIXELS
    return _clusters(active, gw, gh)


def _clusters(active, gw, gh):
    seen = [[False] * gw for _ in range(gh)]
    out = []
    for sy in range(gh):
        for sx in range(gw):
            if not active[sy][sx] or seen[sy][sx]:
                continue
            stack, cells = [(sx, sy)], []
            seen[sy][sx] = True
            while stack:
                x, y = stack.pop()
                cells.append((x, y))
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < gw and 0 <= ny < gh and active[ny][nx] and not seen[ny][nx]:
                        seen[ny][nx] = True
                        stack.append((nx, ny))
            xs = [c[0] for c in cells]
            ys = [c[1] for c in cells]
            bw, bh = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
            fill = len(cells) / (bw * bh)
            if bw >= MIN_CELLS_W and bh >= MIN_CELLS_H and len(cells) >= MIN_CELLS and fill >= MIN_FILL:
                out.append((min(xs), min(ys), bw, bh, fill))
    return out


def _overlap(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / max(1, min(aw * ah, bw * bh)) if inter else 0.0


def _refine_times(frames, w, rect, rate, dur, template_frames=None):
    """Alle Zeitläufe über Template-Abgleich aller Abtastbilder verfeinern.

    template_frames: Indizes der Bilder aus den Fenstern, in denen das
    Rechteck erkannt wurde (dort ist die Einblendung anwesend). So bleibt
    das Template auch bei wiederkehrenden Einblendungen sauber, statt
    über die Lücke zwischen zwei Auftritten gemittelt zu werden.
    Liefert [(start, end), …] – disjunkte Auftritte bleiben getrennt."""
    x, y, bw, bh = rect
    def region(f):
        return [f[(y + dy) * w + x + dx] for dy in range(bh) for dx in range(bw)]
    regions = [region(f) for f in frames]
    idx = [k for k in (template_frames or range(len(frames))) if 0 <= k < len(frames)]
    if not idx:
        idx = list(range(len(frames)))
    # Template: Median der Erkennungs-Bilder (robust gegen Bilder kurz
    # vor/nach dem Erscheinen der Einblendung)
    template = []
    for i in range(bw * bh):
        vals = sorted(regions[k][i] for k in idx)
        template.append(vals[len(vals) // 2])
    # Nur statische Pixel der Erkennungs-Bilder vergleichen: der
    # bewegte Hintergrund im Rechteckrand darf nicht mitzählen.
    mask = []
    for i in range(bw * bh):
        vals = [regions[k][i] for k in idx]
        m = sum(vals) / len(vals)
        std = (sum((v - m) ** 2 for v in vals) / len(vals)) ** 0.5
        if std <= STATIC_STD:
            mask.append(i)
    if len(mask) < 20:
        mask = list(range(bw * bh))
    hits = []
    for i, reg in enumerate(regions):
        d = sum(abs(reg[j] - template[j]) for j in mask) / len(mask)
        if d <= MATCH_DIFF:
            hits.append(i)
    if not hits:
        return []
    # Zusammenhängende Läufe (Lücken bis 1 Bild erlaubt) – alle behalten,
    # damit ein wiederkehrendes Overlay jeden Auftritt als Vorschlag gibt.
    runs, run = [], [hits[0]]
    for i in hits[1:]:
        if i - run[-1] <= 2:
            run.append(i)
        else:
            runs.append(run)
            run = [i]
    runs.append(run)
    return [(r[0] / rate, min(dur, (r[-1] + 1) / rate)) for r in runs]


def analyze(frames, w, h, rate, orig_w, orig_h, dur):
    """Reine Auswertung: Abtastbilder -> Kandidaten in Original-Pixeln."""
    if len(frames) < 4 or w < CELL * MIN_CELLS_W or h < CELL * MIN_CELLS_H:
        return []
    win = max(4, int(round(WINDOW_S * rate)))
    step = max(1, win // 2)
    merged = []  # [x, y, bw, bh, fill, [Fensterstarts]] in Auswertungs-Pixeln
    starts = list(range(0, max(1, len(frames) - win + 1), step))
    if starts[-1] != len(frames) - win and len(frames) > win:
        starts.append(len(frames) - win)
    for s in starts:
        for gx, gy, bw, bh, fill in _window_candidates(frames[s:s + win], w, h):
            rect = (gx * CELL, gy * CELL, bw * CELL, bh * CELL)
            hit = next((m for m in merged if _overlap(rect, m[:4]) >= 0.4), None)
            if hit:
                x1, y1 = min(hit[0], rect[0]), min(hit[1], rect[1])
                x2 = max(hit[0] + hit[2], rect[0] + rect[2])
                y2 = max(hit[1] + hit[3], rect[1] + rect[3])
                hit[0], hit[1], hit[2], hit[3] = x1, y1, x2 - x1, y2 - y1
                hit[4] = max(hit[4], fill)
                if s not in hit[5]:
                    hit[5].append(s)
            else:
                merged.append([rect[0], rect[1], rect[2], rect[3], fill, [s]])
    out = []
    sx, sy = orig_w / w, orig_h / h
    for x, y, bw, bh, fill, windows in merged:
        if bw * bh > 0.3 * w * h:
            continue
        template_frames = sorted({k for s in windows for k in range(s, min(len(frames), s + win))})
        spans = _refine_times(frames, w, (x, y, bw, bh), rate, dur, template_frames)
        if not spans:  # kein Template-Treffer: grober Bereich der Erkennungs-Fenster
            spans = [(windows[0] / rate, min(dur, (windows[-1] + win) / rate))]
        rect = [int(round(x * sx)), int(round(y * sy)),
                int(round(bw * sx)), int(round(bh * sy))]
        rect[2] = min(rect[2], orig_w - rect[0])
        rect[3] = min(rect[3], orig_h - rect[1])
        for start, end in spans:
            if end - start < MIN_DURATION:
                continue
            out.append(Candidate(rect=list(rect), start=round(start, 2), end=round(end, 2),
                                 score=round(fill, 2)))
    out.sort(key=lambda c: (c.start, c.rect[1], c.rect[0]))
    return out


def filter_marked(candidates, marks, scale, dur):
    """Vorschläge verwerfen, die eine vorhandene Einblendungs-Markierung
    räumlich UND zeitlich überlappen. Dieselbe Stelle zu einer anderen
    Zeit (wiederkehrendes Overlay) bleibt ein neuer Vorschlag.
    marks: media.Mark-Liste (rect in Player-Koordinaten), scale: (sx, sy)
    Player -> Original-Pixel, dur: Videolänge für offene Markierungen."""
    sx, sy = scale
    fresh = []
    for c in candidates:
        x, y, w, h = c.rect
        dup = False
        for m in marks:
            if m.kind != "region" or not m.rect:
                continue
            m_end = m.end if m.end is not None else dur
            if not (c.start < m_end and m.start < c.end):
                continue  # keine Zeitüberlappung: kein Duplikat
            mx, my, mw, mh = (m.rect[0] * sx, m.rect[1] * sy, m.rect[2] * sx, m.rect[3] * sy)
            ix = max(0, min(x + w, mx + mw) - max(x, mx))
            iy = max(0, min(y + h, my + mh) - max(y, my))
            if ix * iy >= 0.5 * min(w * h, mw * mh):
                dup = True
                break
        if not dup:
            fresh.append(c)
    return fresh


def scan(path, info, rate=SAMPLE_RATE):
    """Video nach Einblendungen durchsuchen; liefert list[Candidate]."""
    frames, w, h = sample_frames(path, info, rate)
    return analyze(frames, w, h, rate, info["w"], info["h"], info["dur"])
