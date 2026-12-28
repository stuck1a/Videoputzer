"""Bibliothek: zusätzliche Videos im Projekt, ganz oder teilweise einfügen.

Ein LibraryClip liegt in der Projektdatei (Pfad, In-/Out-Punkt,
Einfügeposition). Beim Export werden aktive Clips an ihrer Position in
die Timeline des Hauptvideos geschnitten; media.plan_export normalisiert
sie dafür auf Format und Bildrate des Hauptvideos.
"""
import os
from dataclasses import dataclass
from typing import Optional


@dataclass
class LibraryClip:
    id: int
    path: str
    start: float = 0.0              # In-Punkt im Clip (Sekunden)
    end: Optional[float] = None     # Out-Punkt; None = bis zum Schluss
    at: Optional[float] = None      # Einfügeposition im Hauptvideo; None = nicht eingefügt
    name: str = ""

    @property
    def display(self):
        return self.name or os.path.basename(self.path)

    def duration(self, info):
        end = self.end if self.end is not None else info["dur"]
        return max(0.0, min(end, info["dur"]) - max(0.0, self.start))


@dataclass
class Insert:
    """Aufgelöster Clip für den Export (mit geprobten Clip-Infos)."""
    clip: LibraryClip
    info: dict

    @property
    def path(self):
        return self.clip.path

    @property
    def at(self):
        return self.clip.at

    @property
    def start(self):
        return max(0.0, self.clip.start)

    @property
    def end(self):
        end = self.clip.end if self.clip.end is not None else self.info["dur"]
        return min(end, self.info["dur"])

    @property
    def duration(self):
        return max(0.0, self.end - self.start)


def build_timeline(keep, inserts):
    """Segmentfolge für den Export bauen.

    keep: behaltene Intervalle des Hauptvideos [(a, b), …]
    inserts: Insert-Objekte mit at = Position in der Original-Zeit des
    Hauptvideos. Liegt die Position in einem herausgeschnittenen Stück,
    rutscht der Clip an den Anfang des nächsten behaltenen Stücks
    (bzw. ans Ende). Liefert [("main", a, b) | ("clip", insert), …].
    """
    active = sorted((i for i in inserts if i.at is not None and i.duration > 0.04),
                    key=lambda i: (i.at, i.clip.id))
    segments = []
    pending = list(active)
    for a, b in keep:
        t = a
        while pending and pending[0].at <= b:
            ins = pending.pop(0)
            at = min(max(ins.at, a), b)
            if at - t > 0.04:
                segments.append(("main", t, at))
            segments.append(("clip", ins))
            t = at
        if b - t > 0.04:
            segments.append(("main", t, b))
    for ins in pending:  # hinter dem letzten behaltenen Stück: ans Ende
        segments.append(("clip", ins))
    return segments


def timeline_duration(segments):
    total = 0.0
    for seg in segments:
        total += (seg[2] - seg[1]) if seg[0] == "main" else seg[1].duration
    return total
