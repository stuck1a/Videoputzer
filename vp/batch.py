"""Batch-Lautstärke: mehrere Videos nacheinander normalisieren (ohne KI).

Wiederverwendet die zweistufige Loudnorm-Planung des Einzel-Exports
(media.plan_export ohne Markierungen): Video wird verlustfrei kopiert,
nur die Tonspur wird mit Ziel-Lautheit neu kodiert.
"""
import os
from dataclasses import dataclass
from typing import Optional

from . import media

SUFFIX = "_normalisiert"


@dataclass
class BatchItem:
    path: str
    out: Optional[str] = None
    info: Optional[dict] = None
    plan: Optional[object] = None
    skip: str = ""           # Grund, wenn die Datei übersprungen wird

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def total(self):
        return self.plan.total if self.plan else 0.0


def output_path(path, outdir, taken):
    """Zielpfad mit Suffix; vorhandene Dateien werden nicht überschrieben."""
    base, ext = os.path.splitext(os.path.basename(path))
    cand = os.path.join(outdir, base + SUFFIX + ext)
    n = 2
    while os.path.exists(cand) or os.path.normcase(cand) in taken:
        cand = os.path.join(outdir, f"{base}{SUFFIX}_{n}{ext}")
        n += 1
    taken.add(os.path.normcase(cand))
    return cand


def plan_batch(paths, outdir, target):
    """Für jede Datei einen Plan oder einen Überspring-Grund liefern."""
    items, taken = [], set()
    for path in paths:
        item = BatchItem(path=path)
        try:
            item.info = media.probe(path)
        except Exception as e:  # noqa: BLE001 - Grund wird in der Liste gezeigt
            item.skip = f"nicht lesbar ({e})"
            items.append(item)
            continue
        if not item.info["audio"]:
            item.skip = "keine Tonspur"
            items.append(item)
            continue
        item.out = output_path(path, outdir, taken)
        try:
            item.plan = media.plan_export(path, item.out, item.info, [], "delogo", target,
                                          (1.0, 1.0), None, exact=False)
        except ValueError as e:
            item.skip = str(e)
            item.plan = None
        items.append(item)
    return items


def steps_for(item):
    """Job-Schritte (Label, Argumente/Callable, Dauer) für ein BatchItem.
    ffmpeg schreibt in eine Temp-Datei; danach commit() bzw. bei
    Abbruch/Fehler discard() aufrufen."""
    steps = [(f"{item.name}: Lautstärke wird gemessen …", item.plan.analysis, item.total),
             (f"{item.name}: wird geschrieben …",
              lambda log, plan=item.plan: plan.final(media.parse_loudnorm(log)), item.total)]
    return steps


def commit(item):
    """Fertiges Ergebnis ohne Überschreiben an den Zielpfad bringen;
    eine spät angelegte Datei dort bleibt stehen, item.out weicht aus."""
    item.out = item.plan.commit()
    return item.out


def discard(item):
    """Temp-Datei eines abgebrochenen/fehlgeschlagenen Items entfernen."""
    if item and item.plan:
        item.plan.cleanup()
